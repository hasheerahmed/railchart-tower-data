"""Resume bounded cell collection along a verified saved railway LineString."""
import argparse,csv,gzip,hashlib,json,math,os,sqlite3,time
from collections import deque
from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED
from contextlib import closing
from pathlib import Path
from shapely.geometry import LineString,box,Point
from shapely.prepared import prep
from pyproj import Transformer
try:from .opencellid import local_key,bounds,request_page,normalise,HEADER,CollectionError
except ImportError:from opencellid import local_key,bounds,request_page,normalise,HEADER,CollectionError

TO_METRES=Transformer.from_crs(4326,3857,always_xy=True)
TO_DEGREES=Transformer.from_crs(3857,4326,always_xy=True)

def route_plan(path):
    feature=json.loads(Path(path).read_text(encoding='utf-8'))['features'][0]
    if feature['geometry']['type']!='LineString':raise CollectionError('A verified railway LineString is required.')
    points=[TO_METRES.transform(*p[:2]) for p in feature['geometry']['coordinates']]
    line=LineString(points);prepared=prep(line);side=2000;cells=set()
    for a,b in zip(points,points[1:]):
        if math.dist(a,b)>26000:raise CollectionError('The route contains a gap; do not harvest a guessed straight connection.')
        for x in range(math.floor(min(a[0],b[0])/side),math.floor(max(a[0],b[0])/side)+1):
            for y in range(math.floor(min(a[1],b[1])/side),math.floor(max(a[1],b[1])/side)+1):
                if prepared.intersects(box(x*side,y*side,(x+1)*side,(y+1)*side)):cells.add((x,y))
    if not cells or len(cells)>10000:raise CollectionError('The selected route exceeds the plan budget.')
    result=[]
    for x,y in cells:
        west,south=TO_DEGREES.transform(x*side,y*side);east,north=TO_DEGREES.transform((x+1)*side,(y+1)*side)
        bbox=bounds(','.join(str(p) for p in (south,west,north,east)))
        result.append({'id':str(x)+':'+str(y),'bbox':bbox,'order':line.project(Point((x+.5)*side,(y+.5)*side))})
    return sorted(result,key=lambda row:row['order']),feature.get('properties',{})

def run(path,folder,radio='LTE',max_requests=900,workers=2):
    if radio not in ('LTE','NR','GSM','UMTS') or not 1<=max_requests<=1000 or workers not in (1,2):raise CollectionError('Invalid collection limits.')
    folder=Path(folder);folder.mkdir(exist_ok=True,parents=True);key=local_key();plan,properties=route_plan(path)
    digest=hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]
    progress_path=folder/('route-'+digest+'-'+radio+'.json')
    progress=json.loads(progress_path.read_text()) if progress_path.exists() else {'tiles':{},'requests':0}
    queue=deque(tile for tile in plan if not progress['tiles'].get(tile['id'],{}).get('complete'))
    requests=0;failures=[];inflight={};started=time.monotonic();last_dispatch=0
    def save():
        progress.update(properties=properties,radio=radio,totalTiles=len(plan),phase='Track-intersecting area cells; outer 20 km corridor is not fully queried.',fetchedAt=time.time())
        pending=progress_path.with_suffix('.pending');pending.write_text(json.dumps(progress,indent=2));pending.replace(progress_path)
    with closing(sqlite3.connect(folder/'opencellid.sqlite')) as db,ThreadPoolExecutor(max_workers=workers) as pool:
        db.execute('CREATE TABLE IF NOT EXISTS cells(key TEXT PRIMARY KEY,row_json TEXT NOT NULL)')
        while (queue or inflight) and (requests<max_requests or inflight):
            while queue and len(inflight)<workers and requests<max_requests and not failures:
                delay=.5-(time.monotonic()-last_dispatch)
                if delay>0:time.sleep(delay)
                tile=queue.popleft();offset=progress['tiles'].get(tile['id'],{}).get('nextOffset',0)
                future=pool.submit(request_page,key,tile['bbox'],offset,folder,None,None,radio)
                inflight[future]=(tile,offset);requests+=1;last_dispatch=time.monotonic()
            if not inflight:break
            done,_=wait(inflight,timeout=2,return_when=FIRST_COMPLETED)
            for future in done:
                tile,offset=inflight.pop(future)
                try:rows=future.result()
                except CollectionError as error:failures.append(str(error));continue
                valid=0
                for value in rows:
                    row=normalise(value)
                    if row and row[0]==radio:
                        identity=':'.join(str(x) for x in row[:5]);db.execute('INSERT OR REPLACE INTO cells VALUES(?,?)',(identity,json.dumps(row)));valid+=1
                db.commit();old=progress['tiles'].get(tile['id'],{});complete=len(rows)<50
                progress['tiles'][tile['id']]={'nextOffset':offset+len(rows),'complete':complete,'records':old.get('records',0)+valid}
                progress['requests']+=1;save()
                # Finish one page across the route before paging dense urban cells.
                if not complete:queue.append(tile)
            if requests%25==0 or failures:
                count=db.execute('SELECT count(*) FROM cells').fetchone()[0]
                completed=sum(v.get('complete',False) for v in progress['tiles'].values())
                print(json.dumps({'runRequests':requests,'areasStarted':len(progress['tiles']),'areasComplete':completed,'totalAreas':len(plan),'uniqueCells':count,'elapsedSeconds':round(time.monotonic()-started)}),flush=True)
            if failures and not inflight:break
        count=db.execute('SELECT count(*) FROM cells').fetchone()[0]
        target=folder/'opencellid-india.csv.gz';pending=target.with_suffix('.pending')
        if count:
            with gzip.open(pending,'wt',encoding='utf-8',newline='') as output:
                writer=csv.writer(output);writer.writerow(HEADER)
                for (row,) in db.execute('SELECT row_json FROM cells ORDER BY key'):writer.writerow(json.loads(row))
            pending.replace(target)
        save()
    summary={'uniqueCells':count,'runRequests':requests,'areasComplete':sum(v.get('complete',False) for v in progress['tiles'].values()),'areasWithRecords':sum(v.get('records',0)>0 for v in progress['tiles'].values()),'totalAreas':len(plan),'radio':radio,'failures':failures,'progressFile':str(progress_path),'coverage':'Track-adjacent search areas only. Empty/missing cells remain unsupported. Full 20 km corridor not queried.'}
    (folder/'12629-collection-summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary,indent=2),flush=True)
    return summary

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--route',required=True);parser.add_argument('--radio',default='LTE');parser.add_argument('--max-requests',type=int,default=900);args=parser.parse_args()
    try:result=run(args.route,Path('data'),args.radio,args.max_requests);return int(bool(result['failures']))
    except CollectionError as error:print(str(error));return 1
    except Exception:print('Route collection stopped. Checkpoints and existing records are retained; credentials are not logged.');return 1
if __name__=='__main__':raise SystemExit(main())
