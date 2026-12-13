"""GitHub release checkpoints. Never upload a directory or raw phone observations."""
import argparse,gzip,hashlib,json,os,re,sqlite3,subprocess,tempfile,time,traceback
from contextlib import closing
from pathlib import Path
from pipeline.automate import SCHEMA,BASE_TABLES,TABLES,accounts,connect,initialise as initialise_state,keys,status,plan,priority_progress
from pipeline import audit

MAX_STATE=500_000_000
MAX_COMPRESSED=100_000_000
COLUMNS={
    'meta':['key','value'],
    'jobs':['id','bbox','priority','offset','state','attempts','next_at','error','page_hash'],
    'cells':['key','row_json'],
    'credits':['at','amount'],
    'reservations':['id','created','allowance','used'],
    'invalid_keys':['fingerprint'],
}
V2_COLUMNS={**COLUMNS,
    'jobs':COLUMNS['jobs']+['page_attempt','last_request_id','successful_pages','returned_records','last_success_at'],
    'credits':COLUMNS['credits']+['account'],
    'reservations':COLUMNS['reservations']+['account'],
    'owners':['id','label','cooldown','status'],
    'credentials':['fingerprint','account'],
    'requests':['request_id','run_id','account_id','account_label','area_id','bbox','offset','attempt','retry_of','started','finished','outcome','http_status','provider_code','reason','received','accepted','new_cells','page_complete','retry_at','account_resume'],
    'audit_archives':['day','records','sha256','published_at'],
}

def gh(*arguments,check=True):
    result=subprocess.run(['gh',*arguments],capture_output=True,text=True)
    if check and result.returncode:raise RuntimeError('GitHub operation failed; collection will not reset its saved state.')
    return result

def state_releases():
    query='.[] | select(.tag_name | startswith("state-")) | [.tag_name,.created_at] | @tsv'
    result=gh('api','--paginate',f"repos/{os.environ['GITHUB_REPOSITORY']}/releases?per_page=100",'--jq',query)
    rows=[line.split('\t') for line in result.stdout.splitlines()]
    return sorted((row for row in rows if len(row)==2 and re.fullmatch(r'state-[0-9]+-[0-9]+-(reserved|finished)',row[0])),key=lambda row:row[1],reverse=True)

def validate(path):
    with closing(sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro',uri=True)) as db:
        version=db.execute('PRAGMA user_version').fetchone()[0]
        if version not in (1,SCHEMA) or db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Invalid state database.')
        objects=db.execute("SELECT name,type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND type!='index'").fetchall()
        if {r[0] for r in objects}!=(BASE_TABLES if version==1 else TABLES) or any(r[1]!='table' for r in objects):raise ValueError('Checkpoint contains unexpected data.')
        for table,columns in (COLUMNS if version==1 else V2_COLUMNS).items():
            if [r[1] for r in db.execute('PRAGMA table_info('+table+')')]!=columns:raise ValueError('Unexpected checkpoint columns.')
        for key,value in db.execute('SELECT key,value FROM meta'):
            if not (key in ('legacy-imported','cooldown','failures','status','last_success','active_accounts','audit_started_at') or re.fullmatch(r'plan-[01]-[a-f0-9]{64}-10km-grid1900-v1',key)):raise ValueError('Unexpected checkpoint metadata.')
            if key=='status' and value not in ('ready','collecting','credentials_required','quota_cooldown','request_needs_review','service_cooldown'):raise ValueError('Unexpected checkpoint message.')
            if key=='active_accounts':
                members=json.loads(value)
                if not isinstance(members,list) or any(not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',member) for member in members):raise ValueError('Invalid account aliases.')
            elif key!='status':float(value)
        for row, in db.execute('SELECT row_json FROM cells'):
            value=json.loads(row)
            if not isinstance(value,list) or len(value)!=14 or value[0] not in ('GSM','UMTS','LTE','NR') or any(not isinstance(x,(int,float)) for x in value[1:]):raise ValueError('Only canonical licensed cell records may be published.')
        for identity,bbox,state,error in db.execute('SELECT id,bbox,state,error FROM jobs'):
            if not re.fullmatch(r'e6933-1900-[0-9]+-[0-9]+',identity) or state not in ('pending','retry','complete','blocked') or error not in ('','quota','auth','access','invalid_request','temporary'):raise ValueError('Unexpected job data.')
            if len(bbox.split(','))!=4:raise ValueError('Invalid search rectangle.')
            for x in bbox.split(','):float(x)
        if version==2:
            for row in db.execute('SELECT outcome,reason,account_id,account_label,bbox FROM requests'):
                if row[0] not in audit.OUTCOMES or row[1] not in audit.REASONS or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',row[2]) or not re.fullmatch(r'(Primary account|Account [0-9]{2})',row[3]):raise ValueError('Unexpected audit data.')
                if len(row[4].split(','))!=4:raise ValueError('Invalid audit rectangle.')
                for value in row[4].split(','):float(value)
            for identity,label,cooldown,state in db.execute('SELECT * FROM owners'):
                if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',identity) or not re.fullmatch(r'(Primary account|Account [0-9]{2})',label) or state not in ('ready','collecting','quota_cooldown','credentials_required','access_restricted'):raise ValueError('Unexpected owner state.')

def pack(source,destination,secrets=()):
    """SQLite backup gives a coherent snapshot; exactly this database is published."""
    validate(source);destination=Path(destination);destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        snapshot=Path(folder)/'state.sqlite'
        with closing(connect(source)) as src,closing(sqlite3.connect(snapshot)) as dst:
            src.backup(dst);dst.execute('VACUUM')
        raw=snapshot.read_bytes()
        if len(raw)>MAX_STATE or any(secret and secret.encode() in raw for secret in secrets):raise ValueError('Checkpoint failed the size/credential check.')
        with destination.open('wb') as output:
            with gzip.GzipFile(fileobj=output,mode='wb',mtime=0) as zipped:zipped.write(raw)
    compressed=destination.read_bytes()
    with closing(connect(source)) as db:version=db.execute('PRAGMA user_version').fetchone()[0]
    return dict(schema=version,bytes=len(compressed),sha256=hashlib.sha256(compressed).hexdigest(),uncompressedBytes=len(raw))

def unpack(archive,manifest,target):
    archive=Path(archive);target=Path(target)
    if manifest.get('schema') not in (1,SCHEMA) or archive.stat().st_size>MAX_COMPRESSED:raise ValueError('Invalid checkpoint manifest.')
    raw=archive.read_bytes()
    if len(raw)!=manifest['bytes'] or hashlib.sha256(raw).hexdigest()!=manifest['sha256']:raise ValueError('Checkpoint hash mismatch. Do not start a fresh queue.')
    pending=target.with_suffix('.pending');target.parent.mkdir(parents=True,exist_ok=True)
    try:
        with gzip.open(archive,'rb') as src,pending.open('wb') as dst:
            count=0
            while chunk:=src.read(1_000_000):
                count+=len(chunk)
                if count>MAX_STATE:raise ValueError('Checkpoint too large.')
                dst.write(chunk)
        if count!=manifest['uncompressedBytes']:raise ValueError('Checkpoint size mismatch.')
        validate(pending);pending.replace(target)
    finally:
        if pending.exists():pending.unlink()

def restore(initialise=False):
    repo=os.environ['GITHUB_REPOSITORY']
    # Distinguish a real 404 from a transient/authentication failure. Never reset on a failed download.
    response=gh('api',f'repos/{repo}/releases/tags/collector-state',check=False)
    if response.returncode:
        if 'HTTP 404' not in response.stderr:raise RuntimeError('Cannot read saved state; refusing a quota reset.')
        if not initialise:raise RuntimeError('First setup requires Run workflow → initialise=true. Missing later checkpoints require review.')
        # Existing immutable snapshots mean this is not a genuine first start.
        if state_releases():raise RuntimeError('A previous checkpoint exists. Restore it instead of resetting quota.')
        manifest=json.loads(Path('bootstrap/state.json').read_text())
        unpack('bootstrap/collector.state.gz',manifest,'data/collector.sqlite')
    else:
        with tempfile.TemporaryDirectory() as tmp:
            gh('release','download','collector-state','--pattern','state.json','--dir',tmp)
            manifest=json.loads((Path(tmp)/'state.json').read_text())
            tag=manifest.get('tag','')
            if not re.fullmatch(r'state-[0-9]+-[0-9]+-(reserved|finished)',tag):raise ValueError('Invalid checkpoint pointer.')
            gh('release','download',tag,'--pattern','collector.state.gz','--dir',tmp)
            unpack(Path(tmp)/'collector.state.gz',manifest,'data/collector.sqlite')
    for name in ('railways.geojson','12629-ypr-pune.geojson','16381-pune-klbg.geojson'):
        # Older test/recovery bundles need not contain the later priority route.
        if name=='16381-pune-klbg.geojson' and not (Path('bootstrap')/(name+'.gz')).exists():continue
        with gzip.open(Path('bootstrap')/(name+'.gz'),'rb') as src:Path('data',name).write_bytes(src.read(32_000_001))
    initialise_state('data/collector.sqlite')
    extra=Path('data/16381-pune-klbg.geojson')
    if extra.exists():
        plan('data/collector.sqlite','data/railways.geojson','data/12629-ypr-pune.geojson',additional_priority_routes=[extra])

def publish_audits(path='data/collector.sqlite',output='output/audits',now=None):
    """Keep permanent daily files separately; prune only verified old archives locally."""
    with closing(connect(path)) as db:
        dates={audit.day(row[0]) for row in db.execute('SELECT DISTINCT started FROM requests')}
        now=time.time() if now is None else now
        dates.add(audit.day(now));today=audit.day(now)
        for date in sorted(dates):
            folder=Path(output)/date
            summary,files=audit.export_day(db,date,folder)
            old=db.execute('SELECT records,sha256 FROM audit_archives WHERE day=?',(date,)).fetchone()
            archive_due=date<audit.day(now-7*86400)
            if old and old[0]==summary['requests'] and old[1]==summary['recordSha256'] and not archive_due:continue
            # Preserve a closed day's historical inventory when renewing its archive before pruning.
            if date==today or old is None or old[0]!=summary['requests'] or old[1]!=summary['recordSha256']:
                files.append(audit.export_areas(db,date,folder,now))
            for file in files:
                raw=file.read_bytes()
                if file.suffix=='.gz':raw=gzip.decompress(raw)
                if any(key.encode() in raw for key in keys()):raise ValueError('Audit credential scan failed.')
            tag='audit-'+date
            if gh('release','view',tag,check=False).returncode:
                gh('release','create',tag,'--title',f'Request audit {date} (IST)','--notes','Daily request outcomes, coordinates, retries and missing-area inventory. No API keys or raw phone observations.','--prerelease','--latest=false')
            gh('release','upload',tag,*map(str,files),'--clobber')
            gh('release','edit',tag,'--notes-file',str(folder/f'README-{date}.md'))
            with db:db.execute('INSERT OR REPLACE INTO audit_archives VALUES(?,?,?,?)',(date,summary['requests'],summary['recordSha256'],now))
        with db:audit.prune_archived(db,now)
    from pipeline.daily import publish as publish_daily
    publish_daily(path,output,now)

def checkpoint(phase):
    run_id=os.environ['GITHUB_RUN_ID'];attempt=os.environ['GITHUB_RUN_ATTEMPT']
    tag=f'state-{run_id}-{attempt}-{phase}';Path('output/checkpoint').mkdir(parents=True,exist_ok=True)
    path=Path('output/checkpoint/collector.state.gz')
    manifest=pack('data/collector.sqlite',path,keys());manifest['tag']=tag
    pointer=Path('output/checkpoint/state.json');pointer.write_text(json.dumps(manifest,indent=2)+'\n')
    gh('release','create',tag,str(path),str(pointer),'--title',f'Collector checkpoint {run_id} ({phase})','--notes','Resumable licensed API cells and queue only; no keys or raw phone observations. See DATA-LICENSES.md.','--prerelease','--latest=false')
    release=gh('release','view','collector-state',check=False)
    if release.returncode:gh('release','create','collector-state','--title','Collector progress','--notes','Durable checkpoint pointer. Do not delete or reset to bypass provider limits.','--prerelease','--latest=false')
    gh('release','upload','collector-state',str(pointer),'--clobber')
    summary=status('data/collector.sqlite')
    routes={name:Path('data')/filename for name,filename in [('12629 YPR–PUNE','12629-ypr-pune.geojson'),('16381 PUNE–KLBG','16381-pune-klbg.geojson')] if (Path('data')/filename).exists()}
    if routes:summary['priorityRoutes']=priority_progress('data/collector.sqlite',routes)
    status_path=Path('output/status.json');status_path.write_text(json.dumps(summary,indent=2)+'\n')
    gh('release','upload','collector-state',str(status_path),'--clobber')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as output:
            output.write(f"### Tower collection\n\n{summary['areas'].get('complete',0):,} of {summary['totalAreas']:,} areas searched; {summary['uniqueCells']:,} unique cell records.\n\nState: **{summary['state']}**. Credits available: **{summary['remainingCredits']}**. 10 km corridor; YPR–Pune and Pune–Kalaburagi prioritised. Coverage remains partial; observation age may be unknown.\n")
    # Bounded storage. Keep at least 48 recent snapshots and the current pointer.
    for old,_ in state_releases()[48:]:
        if old!=tag:gh('release','delete',old,'--cleanup-tag','--yes')

def publish():
    meta=json.loads(Path('output/manifest.json').read_text());tag='atlas-'+meta['version']
    gh('release','create',tag,'output/towers.db.gz','output/manifest.json','--title','Tower atlas '+meta['version'],'--notes','Partial 10 km corridor collection. OpenCellID contributors, CC BY-SA 4.0; railway geometry © OpenStreetMap contributors, ODbL 1.0. See DATA-LICENSES.md.','--latest=false')
    meta['downloadUrl']=f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/releases/download/{tag}/towers.db.gz"
    Path('output/latest.json').write_text(json.dumps(meta,indent=2)+'\n')
    if gh('release','view','latest',check=False).returncode:gh('release','create','latest','--title','Latest tower atlas','--notes','Validated immutable atlas discovery pointer.','--latest=false')
    gh('release','upload','latest','output/latest.json','--clobber')

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=('restore','audit','checkpoint','publish'));p.add_argument('--initialise',action='store_true');p.add_argument('--phase',choices=('reserved','finished'));args=p.parse_args()
    try:
        if args.command=='restore':restore(args.initialise)
        elif args.command=='audit':publish_audits()
        elif args.command=='checkpoint':checkpoint(args.phase)
        else:publish()
    except Exception as error:
        frame=traceback.extract_tb(error.__traceback__)[-1]
        print(f'Hosted step failed safely [{type(error).__name__} at {Path(frame.filename).name}:{frame.lineno}]. The existing checkpoint/atlas must be retained; credentials and raw response bodies are not logged.');return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
