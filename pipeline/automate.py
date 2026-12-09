"""Resumable cloud collection. No daemon, local scheduler or secret in the database."""
import argparse,csv,gzip,hashlib,json,os,sqlite3,time
from contextlib import closing
from pathlib import Path
from pipeline.grid import tiles
from pipeline.opencellid import CollectionError,ProviderError,HEADER,fetch_page,local_key,normalise

SCHEMA=1
TABLES={'meta','jobs','cells','credits','reservations','invalid_keys'}
RETRY_DELAYS=(10,60,300,900,86400)

def connect(path):
    db=sqlite3.connect(path,timeout=30);db.row_factory=sqlite3.Row
    db.execute('PRAGMA journal_mode=DELETE');db.execute('PRAGMA synchronous=FULL')
    return db

def initialise(path):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    with closing(connect(path)) as db:
        db.executescript('''PRAGMA user_version=1;
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,bbox TEXT NOT NULL,priority INTEGER NOT NULL,
          offset INTEGER NOT NULL DEFAULT 0,state TEXT NOT NULL DEFAULT 'pending',attempts INTEGER NOT NULL DEFAULT 0,
          next_at REAL NOT NULL DEFAULT 0,error TEXT NOT NULL DEFAULT '',page_hash TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS queue ON jobs(state,next_at,priority);
        CREATE TABLE IF NOT EXISTS cells(key TEXT PRIMARY KEY,row_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS credits(at REAL NOT NULL,amount INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY,created REAL NOT NULL,allowance INTEGER NOT NULL,used INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS invalid_keys(fingerprint TEXT PRIMARY KEY);
        ''');db.commit()

def get(db,key,default='0'):
    row=db.execute('SELECT value FROM meta WHERE key=?',(key,)).fetchone()
    return row[0] if row else default

def put(db,key,value):db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,str(value)))

def plan(path,geometry,priority_route,legacy_folder=None):
    initialise(path)
    with closing(connect(path)) as db:
        for priority,source in enumerate((priority_route,geometry)):
            digest=hashlib.sha256(Path(source).read_bytes()).hexdigest()
            tag=f'plan-{priority}-{digest}-10km-grid1900-v1'
            if get(db,tag)=='1':continue
            # The same grid identity is shared by the pilot and national geometry.
            db.executemany('INSERT INTO jobs(id,bbox,priority) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET priority=min(priority,excluded.priority)',
                           ((identity,bbox,priority) for identity,bbox in tiles(source,10)))
            put(db,tag,1);db.commit()
        if legacy_folder and get(db,'legacy-imported')!='1':
            source=Path(legacy_folder)/'opencellid.sqlite'
            if source.exists():
                with closing(sqlite3.connect(f'{source.resolve().as_uri()}?mode=ro',uri=True)) as old:
                    db.executemany('INSERT OR IGNORE INTO cells VALUES(?,?)',old.execute('SELECT key,row_json FROM cells'))
            ledger=Path(legacy_folder)/'opencellid-budget.json'
            if ledger.exists():
                budget=json.loads(ledger.read_text(encoding='utf-8'))
                db.executemany('INSERT INTO credits VALUES(?,1)',((float(at),) for calls in budget.values() for at in calls))
            put(db,'legacy-imported',1);db.commit()

def keys(folder=Path('.')):
    value=os.environ.get('OPENCELLID_API_KEYS_JSON','').strip()
    if value:
        try:result=json.loads(value)
        except ValueError:raise CollectionError('OPENCELLID_API_KEYS_JSON must be a JSON list; no secret value is logged.') from None
        if not isinstance(result,list) or not result or any(not isinstance(x,str) or not x.strip() for x in result):raise CollectionError('Configure a non-empty list of API keys.')
        return list(dict.fromkeys(x.strip() for x in result))
    return [local_key(folder)]

def reserve(path,run_id,count=80,now=None,api_keys=None):
    """Publish the returned database BEFORE any network requests. Crashes cannot reset quota."""
    now=time.time() if now is None else now
    if not 1<=count<=100:raise ValueError('Reserve 1–100 requests per hosted batch.')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM reservations WHERE id=?',(run_id,)).fetchone():raise ValueError('A run identifier cannot reserve twice.')
        db.execute('DELETE FROM credits WHERE at<?',(now-86400,))
        used=db.execute('SELECT coalesce(sum(amount),0) FROM credits').fetchone()[0]
        due=db.execute("SELECT 1 FROM jobs WHERE state IN ('pending','retry','complete') AND next_at<=? LIMIT 1",(now,)).fetchone()
        invalid={r[0] for r in db.execute('SELECT fingerprint FROM invalid_keys')}
        usable=api_keys is None or any(hashlib.sha256(k.encode()).hexdigest() not in invalid for k in api_keys)
        allowed=min(count,max(0,1000-used)) if float(get(db,'cooldown'))<=now and due and usable else 0
        if allowed:db.execute('INSERT INTO credits VALUES(?,?)',(now,allowed))
        db.execute('INSERT INTO reservations VALUES(?,?,?,0)',(run_id,now,allowed));db.commit()
        return allowed

def work(path,run_id,api_keys,fetcher=fetch_page,clock=time.time,max_seconds=900):
    started=clock();run_requests=0
    with closing(connect(path)) as db:
        reservation=db.execute('SELECT * FROM reservations WHERE id=?',(run_id,)).fetchone()
        if not reservation or clock()-reservation['created']>1800:raise ValueError('A recent, durably published reservation is required.')
        while clock()-started<max_seconds:
            now=clock()
            db.execute('BEGIN IMMEDIATE')
            slot=db.execute('SELECT * FROM reservations WHERE id=?',(run_id,)).fetchone()
            if slot['used']>=slot['allowance'] or float(get(db,'cooldown'))>now:db.rollback();break
            invalid={r[0] for r in db.execute('SELECT fingerprint FROM invalid_keys')}
            available=[k for k in api_keys if hashlib.sha256(k.encode()).hexdigest() not in invalid]
            if not available:put(db,'status','credentials_required');db.commit();break
            row=db.execute("SELECT * FROM jobs WHERE state IN ('pending','retry','complete') AND next_at<=? ORDER BY priority,CASE WHEN state='pending' THEN 0 ELSE 1 END,attempts,id LIMIT 1",(now,)).fetchone()
            if not row:db.rollback();break
            # The lease is committed before transport; timeout/crash recovery retries the same page.
            db.execute("UPDATE jobs SET state='retry',next_at=? WHERE id=?",(now+300,row['id']))
            db.execute('UPDATE reservations SET used=used+1 WHERE id=?',(run_id,));db.commit();run_requests+=1
            offset=0 if row['state']=='complete' else row['offset']
            try:
                records=fetcher(available[0],row['bbox'],offset)
                if not isinstance(records,list) or len(records)>50:raise ProviderError('temporary')
                cleaned=[r for r in (normalise(x) for x in records) if r]
                digest=hashlib.sha256(json.dumps(cleaned,sort_keys=True).encode()).hexdigest()
                if len(records)==50 and digest==row['page_hash'] and offset>0:raise ProviderError('temporary')
                with db:
                    for cell in cleaned:
                        identity=':'.join(map(str,cell[:5]));db.execute('INSERT OR REPLACE INTO cells VALUES(?,?)',(identity,json.dumps(cell)))
                    complete=len(records)<50
                    db.execute('UPDATE jobs SET offset=?,state=?,attempts=0,next_at=?,error=?,page_hash=? WHERE id=?',
                               (0 if complete else offset+len(records),'complete' if complete else 'pending',now+30*86400 if complete else 0,'',digest,row['id']))
                    put(db,'failures',0);put(db,'status','collecting');put(db,'last_success',now)
            except ProviderError as error:
                with db:
                    if error.kind=='quota':
                        put(db,'cooldown',now+max(86400,error.retry_after));put(db,'status','quota_cooldown')
                        db.execute("UPDATE jobs SET state='retry',next_at=?,error='quota' WHERE id=?",(now+max(86400,error.retry_after),row['id']))
                    elif error.kind=='auth':
                        db.execute('INSERT OR IGNORE INTO invalid_keys VALUES(?)',(hashlib.sha256(available[0].encode()).hexdigest(),))
                        db.execute("UPDATE jobs SET state='retry',next_at=0,error='auth' WHERE id=?",(row['id'],))
                    elif error.kind=='invalid':
                        db.execute("UPDATE jobs SET state='blocked',error='invalid_request' WHERE id=?",(row['id'],))
                        put(db,'status','request_needs_review');put(db,'cooldown',now+86400)
                    else:
                        attempts=row['attempts']+1;delay=max(RETRY_DELAYS[min(attempts-1,4)],error.retry_after)
                        db.execute("UPDATE jobs SET state='retry',attempts=?,next_at=?,error='temporary' WHERE id=?",(0 if attempts>=5 else attempts,now+delay,row['id']))
                        failures=int(get(db,'failures'))+1;put(db,'failures',failures)
                        if failures>=5:put(db,'cooldown',now+max(900,error.retry_after));put(db,'status','service_cooldown')
                if error.kind in ('quota','invalid'):break
            # No network wait loop: future retries remain in the durable queue for a later run.
    return run_requests

def status(path,now=None):
    now=time.time() if now is None else now
    with closing(connect(path)) as db:
        counts={r[0]:r[1] for r in db.execute('SELECT state,count(*) FROM jobs GROUP BY state')}
        quota=db.execute('SELECT coalesce(sum(amount),0),min(at) FROM credits WHERE at>?',(now-86400,)).fetchone()
        retry=db.execute("SELECT min(next_at) FROM jobs WHERE state='retry'").fetchone()[0]
        cooldown=float(get(db,'cooldown'));budget_resume=quota[1]+86400 if quota[0]>=1000 and quota[1] is not None else 0
        return dict(schema=SCHEMA,state=get(db,'status','ready'),areas=counts,totalAreas=sum(counts.values()),
                    priorityAreas=db.execute('SELECT count(*) FROM jobs WHERE priority=0').fetchone()[0],
                    uniqueCells=db.execute('SELECT count(*) FROM cells').fetchone()[0],
                    reservedCreditsLast24h=quota[0],remainingCredits=max(0,1000-quota[0]),
                    resumeAfter=max(cooldown,budget_resume,retry or 0) if cooldown>now or budget_resume>now else retry,
                    corridorKm=10,coverageComplete=False,observationAge='Unknown when provider timestamps are absent',
                    checkedAt=now,lastSuccessfulRequest=float(get(db,'last_success')))

def export(path,target):
    with closing(connect(path)) as db,gzip.open(target,'wt',encoding='utf-8',newline='') as dst:
        writer=csv.writer(dst);writer.writerow(HEADER)
        for row in db.execute('SELECT row_json FROM cells ORDER BY key'):writer.writerow(json.loads(row[0]))

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=('plan','reserve','work','status','export'));p.add_argument('--db',default='data/collector.sqlite');p.add_argument('--run-id');p.add_argument('--count',type=int,default=80)
    args=p.parse_args()
    try:
        if args.command=='plan':plan(args.db,'data/railways.geojson','data/12629-ypr-pune.geojson','data')
        elif args.command=='reserve':print(reserve(args.db,args.run_id,args.count,api_keys=keys()))
        elif args.command=='work':print('Requests attempted:',work(args.db,args.run_id,keys()))
        elif args.command=='export':export(args.db,'data/opencellid-india.csv.gz')
        value=status(args.db);Path('output').mkdir(exist_ok=True);Path('output/status.json').write_text(json.dumps(value,indent=2)+'\n',encoding='utf-8')
        if args.command=='status':print(json.dumps(value,indent=2))
    except CollectionError as error:print(str(error));return 1
    except Exception:print('Collector stopped safely. Check configuration and checkpoint integrity; credentials and provider bodies are not logged.');return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
