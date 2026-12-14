"""Bounded batch continuation when GitHub's best-effort cron misses events."""
import argparse,hashlib,json,os,re,sqlite3,tempfile,time,traceback
from contextlib import closing
from pathlib import Path
from pipeline.automate import connect,status
from pipeline.hosted import gh

MAX_DEPTH=32


def decision(path,run_id,depth,count,now=None):
    now=time.time() if now is None else now
    if not 0<=depth<=MAX_DEPTH:raise ValueError('Invalid continuation depth.')
    if count!=45:return False,'connection_check'
    if depth==MAX_DEPTH:return False,'chain_limit'
    value=status(path,now)
    if value['availableCredits']<=0:return False,'budget_or_cooldown'
    with closing(connect(path)) as db:
        successes=db.execute("SELECT count(*) FROM requests WHERE run_id=? AND outcome='success'",(run_id,)).fetchone()[0]
        due=db.execute("SELECT 1 FROM jobs WHERE state IN ('pending','retry') AND next_at<=? LIMIT 1",(now,)).fetchone()
    if not successes:return False,'no_successful_progress'
    if not due:return False,'no_due_unfinished_areas'
    return True,'unfinished_areas_and_budget'


def start_next(path,run_id,depth,count,now=None):
    allowed,reason=decision(path,run_id,depth,count,now)
    if not allowed:
        print('Continuation stopped:',reason);return False
    dispatch_batch(depth+1)
    print('Next paced batch dispatched; continuation depth',depth+1)
    return True


def dispatch_batch(depth=0):
    if not 0<=depth<=MAX_DEPTH:raise ValueError('Invalid continuation depth.')
    # A queued successor must use fresh main and restore the just-published checkpoint.
    repo=os.environ['GITHUB_REPOSITORY']
    branch=gh('api',f'repos/{repo}','--jq','.default_branch').stdout.strip()
    # The REST endpoint requires a string for a workflow's number input.
    payload=json.dumps({'ref':branch,'inputs':{'initialise':False,'requests_per_account':'45','continue_collection':True,'continuation_depth':str(depth)}})
    # gh's --input filename avoids shell quoting and never includes account tokens.
    with tempfile.TemporaryDirectory() as folder:
        request=Path(folder)/'dispatch.json';request.write_text(payload,encoding='utf-8')
        result=gh('api','--method','POST',f'repos/{repo}/actions/workflows/collect-towers.yml/dispatches','--input',str(request),check=False)
        if result.returncode:
            match=re.search(r'HTTP (\d{3})',result.stderr or '')
            raise RuntimeError('Successor dispatch HTTP '+(match.group(1) if match else 'unknown'))


def collector_source(path='data/collector.sqlite',geometry='data/railways.geojson'):
    """Fingerprint cell contents, not quota/audit changes or the calendar date."""
    digest=hashlib.sha256(b'railchart-atlas-10km-builder-v1\n')
    digest.update(Path(geometry).read_bytes());digest.update(b'\n')
    count=0
    with closing(sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro',uri=True)) as db:
        for key,row in db.execute('SELECT key,row_json FROM cells ORDER BY key'):
            digest.update(json.dumps([key,json.loads(row)],separators=(',',':')).encode());digest.update(b'\n');count+=1
    return dict(sha256=digest.hexdigest(),cellCount=count)


def needs_atlas(meta,source,force=False):
    if force or meta is None:return True
    return meta.get('collectorSha256')!=source['sha256'] or meta.get('collectorCellCount')!=source['cellCount']


def atlas_due(source,force=False):
    repo=os.environ['GITHUB_REPOSITORY']
    release=gh('api',f'repos/{repo}/releases/tags/latest',check=False)
    if release.returncode:
        if 'HTTP 404' not in release.stderr:raise RuntimeError('Cannot check existing atlas.')
        return True
    with tempfile.TemporaryDirectory() as folder:
        gh('release','download','latest','--pattern','latest.json','--dir',folder)
        return needs_atlas(json.loads((Path(folder)/'latest.json').read_text()),source,force)


def refresh_atlas(force=False,path='data/collector.sqlite',geometry='data/railways.geojson',output='output'):
    if Path(output)!=Path('output'):raise ValueError('Hosted publication requires the standard output directory.')
    source=collector_source(path,geometry)
    if not atlas_due(source,force):
        print('Atlas is current; collected cell data and railway geometry are unchanged.');return False
    from pipeline.automate import export
    from pipeline.build import build
    from pipeline.hosted import publish
    csv_path=Path(output)/'collected-cells.csv.gz';csv_path.parent.mkdir(parents=True,exist_ok=True)
    export(path,csv_path)
    result=build([csv_path],geometry,output,radius_km=10,source_name='OpenCellID railway corridor collection (partial)',source_license='CC-BY-SA-4.0',collector_source=source)
    # The publisher uses the workflow's output directory and advances latest only after upload succeeds.
    publish()
    print(json.dumps(dict(publishedVersion=result['version'],collectedCells=source['cellCount'],publishedCells=result['cellCount'],bytes=result['bytes'],collectorSha256=source['sha256'])))
    if destination:=os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(destination,'a',encoding='utf-8') as summary:
            summary.write(f"### Published tower database\n\nVersion: **{result['version']}**. Collected: **{source['cellCount']:,}** cell records; retained in the validated 10 km atlas: **{result['cellCount']:,}**.\n\nThe app discovery pointer is `latest/latest.json`. Unchanged data is not rebuilt.\n")
    return True


def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=('next','atlas'));parser.add_argument('--force',action='store_true');args=parser.parse_args()
    try:
        depth=int(os.environ.get('CONTINUATION_DEPTH','0'))
        if args.command=='next':start_next('data/collector.sqlite',os.environ['RUN_ID'],depth,int(os.environ.get('REQUESTS_PER_ACCOUNT','45')))
        else:refresh_atlas(force=args.force)
    except Exception as error:
        frame=traceback.extract_tb(error.__traceback__)[-1]
        code=re.search(r'Successor dispatch HTTP (\d{3}|unknown)',str(error))
        print(f'Batch continuation/atlas check stopped safely [{type(error).__name__} at {Path(frame.filename).name}:{frame.lineno}]'+(' '+code.group(0) if code else '')+'; no credentials logged.');return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
