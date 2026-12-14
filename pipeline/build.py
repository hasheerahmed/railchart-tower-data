"""Streaming, source-agnostic India tower atlas. Never publish raw phone observations."""
import argparse,csv,gzip,hashlib,json,math,os,sqlite3,sys,tempfile
from datetime import datetime,timezone
from pathlib import Path
from shapely.geometry import Point,LineString,box
from shapely.strtree import STRtree
from pyproj import Transformer,Geod

SCHEMA=1
RADIOS={'GSM','UMTS','LTE','NR','CDMA'}
GEOD=Geod(ellps='WGS84')
TO_METRES=Transformer.from_crs(4326,3857,always_xy=True)
TO_DEGREES=Transformer.from_crs(3857,4326,always_xy=True)

def cell_key(row):return ':'.join(str(row[k]) for k in ('radio','mcc','mnc','area','cell'))

def read_cells(paths):
    for path in paths:
        opener=gzip.open if str(path).endswith('.gz') else open
        with opener(path,'rt',encoding='utf-8-sig',newline='') as source:
            for p in csv.reader(source):
                if len(p)<8 or p[0] not in RADIOS:continue
                try:
                    row=dict(radio=p[0],mcc=int(p[1]),mnc=int(p[2]),area=int(p[3]),cell=int(p[4]),lng=float(p[6]),lat=float(p[7]),range_m=max(500,float(p[8]) if len(p)>8 and p[8] else 2500),updated=int(p[12]) if len(p)>12 and p[12] else 0)
                    if row['mcc'] not in (404,405) or not(0<=row['mnc']<=999 and 0<=row['area']<2147483647 and 0<=row['cell']<9223372036854775807 and 6<=row['lat']<=38 and 67<=row['lng']<=99):continue
                    if not all(math.isfinite(row[k]) for k in ('lat','lng','range_m')):continue
                    row['key']=cell_key(row);yield row
                except (ValueError,OverflowError):continue

class Tracks:
    def __init__(self,path):
        value=json.loads(Path(path).read_text(encoding='utf-8'))
        self.lines=[];self.records=[]
        features=value.get('features',[]) if value.get('type')=='FeatureCollection' else [dict(geometry=value,properties={})]
        for feature in features:
            geometry=feature.get('geometry') or {};coordinates=geometry.get('coordinates',[])
            paths=[coordinates] if geometry.get('type')=='LineString' else coordinates if geometry.get('type')=='MultiLineString' else []
            for coords in paths:
                if len(coords)<2:continue
                # Short spatial-index pieces avoid one long line's bounding box spanning half India.
                for start in range(0,len(coords)-1,127):
                    part=coords[start:start+128]
                    if len(part)<2:continue
                    if not all(len(p)>=2 and all(isinstance(v,(int,float)) and math.isfinite(v) for v in p[:2]) and -180<=p[0]<=180 and -90<=p[1]<=90 for p in part):raise ValueError('Invalid railway geometry.')
                    part=[p[:2] for p in part];identity=hashlib.sha256(json.dumps(part,separators=(',',':')).encode()).hexdigest()[:24]
                    length=abs(GEOD.line_length(*zip(*part)))/1000
                    if not length:continue
                    line=LineString([TO_METRES.transform(*p) for p in part]);self.lines.append(line);self.records.append((identity,length))
        if not self.lines:raise ValueError('No railway lines were supplied.')
        self.index=STRtree(self.lines)
    def near(self,lat,lng,radius):
        point=Point(*TO_METRES.transform(lng,lat));limit=radius/max(.5,math.cos(math.radians(lat)))+100
        found=[]
        for index in self.index.query(box(point.x-limit,point.y-limit,point.x+limit,point.y+limit)):
            line=self.lines[int(index)];along=line.project(point);snap=line.interpolate(along);lon2,lat2=TO_DEGREES.transform(snap.x,snap.y)
            metres=abs(GEOD.inv(lng,lat,lon2,lat2)[2])
            if metres<=radius:
                identity,length=self.records[int(index)];found.append((identity,round(metres),length*along/line.length,lat2,lon2))
        unique={r[0]:r for r in sorted(found,key=lambda r:r[1],reverse=True)}
        return sorted(unique.values(),key=lambda r:r[1])[:8]

def schema(db):
    db.executescript('''PRAGMA journal_mode=DELETE;PRAGMA user_version=1;
    CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL) WITHOUT ROWID;
    CREATE TABLE cells(key TEXT PRIMARY KEY,radio TEXT NOT NULL,mcc INTEGER NOT NULL,mnc INTEGER NOT NULL,area INTEGER NOT NULL,cell INTEGER NOT NULL,lat REAL NOT NULL,lng REAL NOT NULL,range_m REAL NOT NULL,updated INTEGER NOT NULL) WITHOUT ROWID;
    CREATE TABLE routes(route_id TEXT PRIMARY KEY,length_km REAL NOT NULL) WITHOUT ROWID;
    CREATE TABLE route_cells(cell_key TEXT NOT NULL,route_id TEXT NOT NULL,offset_m INTEGER NOT NULL,path_km REAL NOT NULL,lat REAL NOT NULL,lng REAL NOT NULL,PRIMARY KEY(cell_key,route_id)) WITHOUT ROWID;
    CREATE TABLE coverage(cell_key TEXT NOT NULL,lat REAL NOT NULL,lng REAL NOT NULL,accuracy_m REAL NOT NULL,samples INTEGER NOT NULL,contributors INTEGER NOT NULL,seen_day TEXT NOT NULL,PRIMARY KEY(cell_key,lat,lng)) WITHOUT ROWID;
    CREATE INDEX cells_bbox ON cells(lat,lng);''')

def build(csv_paths,geometry,output,coverage=(),radius_km=20,source_name='OpenCellID',source_license='CC-BY-SA-4.0',test_only=False,collector_source=None):
    if not 1<=radius_km<=20:raise ValueError('Corridor must be between 1 and 20 km.')
    if source_license not in ('CC-BY-SA-4.0','CC0-1.0','RailChart-opt-in-aggregates') and not test_only:raise ValueError('A verified redistribution licence is required.')
    tracks=Tracks(geometry);output=Path(output);output.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ');temporary=output/'towers.pending.db'
    if temporary.exists():temporary.unlink()
    db=sqlite3.connect(temporary);schema(db);count=0;last_seen=0
    db.executemany('INSERT OR IGNORE INTO routes VALUES(?,?)',tracks.records)
    try:
        for row in read_cells(csv_paths):
            candidates=tracks.near(row['lat'],row['lng'],radius_km*1000)
            if not candidates:continue
            old=db.execute('SELECT updated FROM cells WHERE key=?',(row['key'],)).fetchone()
            if old and old[0]>=row['updated']:continue
            db.execute('INSERT OR REPLACE INTO cells VALUES(?,?,?,?,?,?,?,?,?,?)',tuple(row[k] for k in ('key','radio','mcc','mnc','area','cell','lat','lng','range_m','updated')))
            db.execute('DELETE FROM route_cells WHERE cell_key=?',(row['key'],))
            db.executemany('INSERT INTO route_cells VALUES(?,?,?,?,?,?)',[(row['key'],*c) for c in candidates]);count+=1;last_seen=max(last_seen,row['updated'])
            if count%10000==0:db.commit()
        for row in coverage:
            # Only private-server aggregates meeting the published release threshold enter the file.
            if int(row.get('contributors',0))<3 or int(row.get('days',0))<2 or int(row.get('samples',0))<5:continue
            if row.get('radio') not in RADIOS or int(row.get('mcc',0)) not in (404,405):continue
            lat,lng=float(row['lat']),float(row['lng'])
            if not tracks.near(lat,lng,radius_km*1000):continue
            key=cell_key(row)
            db.execute('INSERT OR REPLACE INTO coverage VALUES(?,?,?,?,?,?,?)',(key,lat,lng,max(100,float(row.get('accuracy_m',150))),int(row['samples']),int(row['contributors']),str(row['seen_day'])))
            try:last_seen=max(last_seen,int(datetime.fromisoformat(str(row['seen_day'])+'T00:00:00+00:00').timestamp()))
            except ValueError:pass
        cells=db.execute('SELECT count(*) FROM cells').fetchone()[0];cover=db.execute('SELECT count(*) FROM coverage').fetchone()[0]
        if not cells and not cover:raise ValueError('No usable Indian tower/coverage records. Existing published release must be retained.')
        metadata={'schema':SCHEMA,'version':stamp,'builtAt':datetime.now(timezone.utc).isoformat(),'corridorKm':radius_km,'cellCount':cells,'coverageCount':cover,'source':source_name,'sourceLicense':'CC-BY-SA-4.0' if source_license=='RailChart-opt-in-aggregates' else source_license,'sourceLastSeen':last_seen,'testOnly':test_only,'geometryAttribution':'© OpenStreetMap contributors, ODbL 1.0','cellAttribution':'OpenCellID contributors, CC BY-SA 4.0' if source_license=='CC-BY-SA-4.0' else source_name}
        if collector_source:
            metadata.update(collectorSha256=collector_source['sha256'],collectorCellCount=collector_source['cellCount'])
        db.executemany('INSERT INTO metadata VALUES(?,?)',[(k,json.dumps(v)) for k,v in metadata.items()]);db.commit()
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Database integrity check failed.')
        db.execute('VACUUM');db.close();db=None
        target=output/'towers.db';os.replace(temporary,target)
        compressed=output/'towers.db.gz'
        with target.open('rb') as src,compressed.open('wb') as dst:
            with gzip.GzipFile(fileobj=dst,mode='wb',mtime=0,compresslevel=9) as zipped:
                import shutil;shutil.copyfileobj(src,zipped)
        metadata.update(file='towers.db.gz',sha256=hashlib.sha256(compressed.read_bytes()).hexdigest(),bytes=compressed.stat().st_size,uncompressedBytes=target.stat().st_size)
        (output/'manifest.json').write_text(json.dumps(metadata,indent=2)+'\n',encoding='utf-8')
        return metadata
    finally:
        if db:db.close()
        if temporary.exists():temporary.unlink()

def main():
    p=argparse.ArgumentParser();p.add_argument('--csv',action='append',default=[]);p.add_argument('--geometry',required=True);p.add_argument('--coverage');p.add_argument('--output',default='output');p.add_argument('--radius-km',type=float,default=20);p.add_argument('--source-name',default='OpenCellID');p.add_argument('--source-license',default='CC-BY-SA-4.0');p.add_argument('--test-only',action='store_true');a=p.parse_args()
    try:
        result=build(a.csv,a.geometry,a.output,json.loads(Path(a.coverage).read_text()) if a.coverage else (),a.radius_km,a.source_name,a.source_license,a.test_only)
        print(json.dumps({k:result[k] for k in ('version','cellCount','coverageCount','bytes','sourceLastSeen','testOnly')}))
    except Exception as e:print('Atlas build failed: '+str(e),file=sys.stderr);return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
