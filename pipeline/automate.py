"""Resumable cloud collection. No daemon, local scheduler or secret in the database."""
import argparse,csv,gzip,hashlib,json,os,re,sqlite3,time,uuid
from contextlib import closing
from pathlib import Path
from pipeline.grid import tiles
from pipeline.opencellid import CollectionError,ProviderError,HEADER,fetch_page,local_key,normalise
from pipeline import audit

SCHEMA=2
BASE_TABLES={'meta','jobs','cells','credits','reservations','invalid_keys'}
TABLES=BASE_TABLES|{'owners','credentials','requests','audit_archives'}
RETRY_DELAYS=(10,60,300,900,86400)

def connect(path):
    db=sqlite3.connect(path,timeout=30);db.row_factory=sqlite3.Row
    db.execute('PRAGMA journal_mode=DELETE');db.execute('PRAGMA synchronous=FULL')
    return db

def initialise(path):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    with closing(connect(path)) as db:
        version=db.execute('PRAGMA user_version').fetchone()[0]
        if version not in (0,1,2):raise ValueError('Unsupported collector schema.')
        if version==0:db.executescript('''PRAGMA user_version=1;
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,bbox TEXT NOT NULL,priority INTEGER NOT NULL,
          offset INTEGER NOT NULL DEFAULT 0,state TEXT NOT NULL DEFAULT 'pending',attempts INTEGER NOT NULL DEFAULT 0,
          next_at REAL NOT NULL DEFAULT 0,error TEXT NOT NULL DEFAULT '',page_hash TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS queue ON jobs(state,next_at,priority);
        CREATE TABLE IF NOT EXISTS cells(key TEXT PRIMARY KEY,row_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS credits(at REAL NOT NULL,amount INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY,created REAL NOT NULL,allowance INTEGER NOT NULL,used INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS invalid_keys(fingerprint TEXT PRIMARY KEY);
        ''')
        if version<2:
            db.execute('BEGIN IMMEDIATE')
            try:
                db.execute("ALTER TABLE credits ADD COLUMN account TEXT NOT NULL DEFAULT 'primary'")
                db.execute("CREATE TABLE reservations_v2(id TEXT NOT NULL,created REAL NOT NULL,allowance INTEGER NOT NULL,used INTEGER NOT NULL DEFAULT 0,account TEXT NOT NULL DEFAULT 'primary',PRIMARY KEY(id,account))")
                db.execute("INSERT INTO reservations_v2 SELECT id,created,allowance,used,'primary' FROM reservations")
                db.execute('DROP TABLE reservations');db.execute('ALTER TABLE reservations_v2 RENAME TO reservations')
                for definition in ("page_attempt INTEGER NOT NULL DEFAULT 0","last_request_id TEXT NOT NULL DEFAULT ''","successful_pages INTEGER NOT NULL DEFAULT 0","returned_records INTEGER NOT NULL DEFAULT 0","last_success_at REAL NOT NULL DEFAULT 0"):
                    db.execute('ALTER TABLE jobs ADD COLUMN '+definition)
                db.execute("CREATE TABLE owners(id TEXT PRIMARY KEY,label TEXT NOT NULL,cooldown REAL NOT NULL DEFAULT 0,status TEXT NOT NULL DEFAULT 'ready')")
                db.execute("CREATE TABLE credentials(fingerprint TEXT PRIMARY KEY,account TEXT NOT NULL)")
                old_quota=get(db,'status','ready')=='quota_cooldown'
                db.execute('INSERT INTO owners(id,label,cooldown) VALUES(?,?,?)',('primary','Primary account',float(get(db,'cooldown')) if old_quota else 0))
                if old_quota:put(db,'cooldown',0)
                audit.create(db);db.execute('PRAGMA user_version=2');db.commit()
            except BaseException:db.rollback();raise

def get(db,key,default='0'):
    row=db.execute('SELECT value FROM meta WHERE key=?',(key,)).fetchone()
    return row[0] if row else default

def put(db,key,value):db.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',(key,str(value)))

def plan(path,geometry,priority_route,legacy_folder=None,additional_priority_routes=()):
    initialise(path)
    with closing(connect(path)) as db:
        sources=[(0,priority_route),*((0,p) for p in additional_priority_routes),(1,geometry)]
        for priority,source in sources:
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
                db.executemany('INSERT INTO credits(at,amount) VALUES(?,1)',((float(at),) for calls in budget.values() for at in calls))
            put(db,'legacy-imported',1);db.commit()


def priority_progress(path,sources):
    """Count each route independently; overlapping boxes are collected only once."""
    with closing(connect(path)) as db:
        jobs={row['id']:row['state'] for row in db.execute('SELECT id,state FROM jobs WHERE priority=0')}
    result={}
    for name,source in sources.items():
        identities={identity for identity,_ in tiles(source,10)}
        counts={state:sum(jobs.get(identity)==state for identity in identities) for state in ('complete','pending','retry','blocked')}
        counts['missing']=sum(identity not in jobs for identity in identities)
        result[name]=dict(totalAreas=len(identities),areas=counts,completedPercent=round(100*counts['complete']/len(identities),2))
    return result

def legacy_keys(folder=Path('.')):
    value=os.environ.get('OPENCELLID_API_KEYS_JSON','').strip()
    if value:
        try:result=json.loads(value)
        except ValueError:raise CollectionError('OPENCELLID_API_KEYS_JSON must be a JSON list; no secret value is logged.') from None
        if not isinstance(result,list) or not result or any(not isinstance(x,str) or not x.strip() for x in result):raise CollectionError('Configure a non-empty list of API keys.')
        return list(dict.fromkeys(x.strip() for x in result))
    return [local_key(folder)]

def accounts(folder=Path('.')):
    value=os.environ.get('OPENCELLID_ACCOUNT_TOKENS','').strip()
    if not value:return [dict(id='primary',label='Primary account',keys=legacy_keys(folder))]
    tokens=list(dict.fromkeys(line.strip() for line in value.splitlines() if line.strip()))
    if not 1<=len(tokens)<=50 or any(len(key)>4096 or any(ord(ch)<33 or ord(ch)==127 for ch in key) or key.startswith(('[','{','"','PASTE_','TOKEN_','YOUR_')) for key in tokens):
        raise CollectionError('Use one real token per line in OPENCELLID_ACCOUNT_TOKENS, from a different account on every line; no quotes or commas.')
    return [dict(id='a_'+hashlib.sha256(key.encode()).hexdigest()[:16],label=f'Account {i+1:02d}',keys=[key]) for i,key in enumerate(tokens)]

def keys(folder=Path('.')):return list(dict.fromkeys(key for owner in accounts(folder) for key in owner['keys']))

def bind_accounts(db,configured):
    """A known credential keeps its original owner and budget, even if reordered."""
    primary=os.environ.get('OPENCELLID_API_KEY','').strip()
    if primary:db.execute('INSERT OR IGNORE INTO credentials VALUES(?,?)',(hashlib.sha256(primary.encode()).hexdigest(),'primary'))
    resolved={}
    for item in configured:
        fingerprints=[hashlib.sha256(key.encode()).hexdigest() for key in item['keys']]
        known={r[0] for fingerprint in fingerprints for r in db.execute('SELECT account FROM credentials WHERE fingerprint=?',(fingerprint,))}
        if len(known)>1:raise CollectionError('Credentials previously assigned to different accounts cannot be regrouped automatically.')
        identity=next(iter(known)) if known else item['id']
        db.execute('INSERT OR IGNORE INTO owners(id,label) VALUES(?,?)',(identity,item['label']))
        db.execute('UPDATE owners SET label=? WHERE id=?',(item['label'],identity))
        db.executemany('INSERT OR IGNORE INTO credentials VALUES(?,?)',((fingerprint,identity) for fingerprint in fingerprints))
        target=resolved.setdefault(identity,dict(id=identity,label=item['label'],keys=[]))
        target['keys'].extend(key for key in item['keys'] if key not in target['keys'])
    put(db,'active_accounts',json.dumps(list(resolved)))
    return list(resolved.values())

def reserve(path,run_id,count=45,now=None,api_keys=None,configured=None):
    """Publish the returned database BEFORE any network requests. Crashes cannot reset quota."""
    now=time.time() if now is None else now
    if not 1<=count<=100:raise ValueError('Reserve 1–100 requests per hosted batch.')
    configured=configured or [dict(id='primary',label='Primary account',keys=api_keys or ['unbound-test-credential'])]
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM reservations WHERE id=?',(run_id,)).fetchone():raise ValueError('A run identifier cannot reserve twice.')
        db.execute('DELETE FROM credits WHERE at<?',(now-86400,))
        due=db.execute("SELECT 1 FROM jobs WHERE state IN ('pending','retry','complete') AND next_at<=? LIMIT 1",(now,)).fetchone()
        invalid={r[0] for r in db.execute('SELECT fingerprint FROM invalid_keys')}
        total=0
        for owner in bind_accounts(db,configured):
            used=db.execute('SELECT coalesce(sum(amount),0) FROM credits WHERE account=?',(owner['id'],)).fetchone()[0]
            owner_state=db.execute('SELECT * FROM owners WHERE id=?',(owner['id'],)).fetchone()
            usable=any(hashlib.sha256(key.encode()).hexdigest() not in invalid for key in owner['keys'])
            allowed=min(count,max(0,1000-used)) if float(get(db,'cooldown'))<=now and owner_state['cooldown']<=now and due and usable else 0
            if allowed:db.execute('INSERT INTO credits VALUES(?,?,?)',(now,allowed,owner['id']))
            db.execute('INSERT INTO reservations VALUES(?,?,?,0,?)',(run_id,now,allowed,owner['id']));total+=allowed
        db.commit();return total

def work(path,run_id,api_keys=None,fetcher=fetch_page,clock=time.time,max_seconds=900,configured=None,min_interval=.5,sleep=time.sleep):
    started=clock();run_requests=0
    configured=configured or [dict(id='primary',label='Primary account',keys=api_keys or [])]
    with closing(connect(path)) as db:
        reservation=db.execute('SELECT * FROM reservations WHERE id=?',(run_id,)).fetchone()
        if not reservation or clock()-reservation['created']>1800:raise ValueError('A recent, durably published reservation is required.')
        with db:
            owners=bind_accounts(db,configured)
            if get(db,'audit_started_at')=='0':put(db,'audit_started_at',clock())
            # Observable unfinished requests from earlier saved runs are uncertain, never invented successes.
            db.execute("UPDATE requests SET outcome='unconfirmed',reason='interrupted',finished=? WHERE outcome='started' AND run_id!=?",(clock(),run_id))
        cursor=0;last_start=None
        while clock()-started<max_seconds:
            if last_start is not None:
                wait=min_interval-(clock()-last_start)
                if wait>0:sleep(wait)
            if clock()-started>=max_seconds:break
            now=clock()
            db.execute('BEGIN IMMEDIATE')
            if float(get(db,'cooldown'))>now:db.rollback();break
            invalid={r[0] for r in db.execute('SELECT fingerprint FROM invalid_keys')}
            selected=None
            for step in range(len(owners)):
                index=(cursor+step)%len(owners);candidate=owners[index]
                slot=db.execute('SELECT * FROM reservations WHERE id=? AND account=?',(run_id,candidate['id'])).fetchone()
                state=db.execute('SELECT * FROM owners WHERE id=?',(candidate['id'],)).fetchone()
                available=[key for key in candidate['keys'] if hashlib.sha256(key.encode()).hexdigest() not in invalid]
                if not available:
                    db.execute("UPDATE owners SET status='credentials_required' WHERE id=?",(candidate['id'],));continue
                if slot and slot['used']<slot['allowance'] and state['cooldown']<=now:
                    selected=(candidate,available[0]);cursor=(index+1)%len(owners);break
            if selected is None:db.commit();break
            owner,key=selected
            row=db.execute("SELECT * FROM jobs WHERE state IN ('pending','retry','complete') AND next_at<=? ORDER BY CASE WHEN state='complete' THEN 1 ELSE 0 END,priority,CASE WHEN state='retry' THEN 0 ELSE 1 END,attempts,id LIMIT 1",(now,)).fetchone()
            if not row:db.commit();break
            offset=0 if row['state']=='complete' else row['offset'];request_id=uuid.uuid4().hex
            attempt=row['page_attempt']+1 if row['state']!='complete' else 1
            # The lease is committed before transport; timeout/crash recovery retries the same page.
            db.execute("UPDATE jobs SET state='retry',offset=?,next_at=?,page_attempt=?,last_request_id=? WHERE id=?",(offset,now+300,attempt,request_id,row['id']))
            db.execute('UPDATE reservations SET used=used+1 WHERE id=? AND account=?',(run_id,owner['id']))
            db.execute('INSERT INTO requests(request_id,run_id,account_id,account_label,area_id,bbox,offset,attempt,retry_of,started) VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (request_id,run_id,owner['id'],owner['label'],row['id'],row['bbox'],offset,attempt,row['last_request_id'] if attempt>1 else '',now))
            db.commit();run_requests+=1;last_start=now;audit.emit(db,request_id)
            try:
                records=fetcher(key,row['bbox'],offset)
                if not isinstance(records,list) or len(records)>50:raise ProviderError('temporary',reason='invalid_page')
                cleaned=[r for r in (normalise(x) for x in records) if r]
                with db:db.execute('UPDATE requests SET received=?,accepted=? WHERE request_id=?',(len(records),len(cleaned),request_id))
                digest=hashlib.sha256(json.dumps(records,sort_keys=True).encode()).hexdigest()
                if len(records)==50 and digest==row['page_hash'] and offset>0:raise ProviderError('temporary',reason='repeated_page')
                finished=clock();new_count=0
                with db:
                    for cell in cleaned:
                        identity=':'.join(map(str,cell[:5]))
                        if db.execute('SELECT 1 FROM cells WHERE key=?',(identity,)).fetchone() is None:new_count+=1
                        db.execute('INSERT OR REPLACE INTO cells VALUES(?,?)',(identity,json.dumps(cell)))
                    complete=len(records)<50
                    db.execute("UPDATE jobs SET offset=?,state=?,attempts=0,next_at=?,error='',page_hash=?,page_attempt=0,last_request_id='',successful_pages=successful_pages+1,returned_records=returned_records+?,last_success_at=? WHERE id=?",
                               (0 if complete else offset+len(records),'complete' if complete else 'pending',finished+30*86400 if complete else 0,digest,len(records),finished,row['id']))
                    db.execute("UPDATE requests SET outcome='success',finished=?,http_status=200,received=?,accepted=?,new_cells=?,page_complete=? WHERE request_id=?",(finished,len(records),len(cleaned),new_count,int(complete),request_id))
                    db.execute("UPDATE owners SET status='collecting' WHERE id=?",(owner['id'],))
                    put(db,'failures',0);put(db,'status','collecting');put(db,'last_success',finished)
            except ProviderError as error:
                finished=clock();retry_at=0;resume_at=0
                with db:
                    if error.kind=='quota':
                        resume_at=finished+max(86400,error.retry_after);retry_at=finished+60
                        db.execute("UPDATE owners SET cooldown=?,status='quota_cooldown' WHERE id=?",(resume_at,owner['id']))
                        put(db,'status','quota_cooldown')
                        db.execute("UPDATE jobs SET state='retry',next_at=?,error='quota' WHERE id=?",(retry_at,row['id']))
                    elif error.kind=='auth':
                        db.execute('INSERT OR IGNORE INTO invalid_keys VALUES(?)',(hashlib.sha256(key.encode()).hexdigest(),))
                        db.execute("UPDATE jobs SET state='retry',next_at=0,error='auth' WHERE id=?",(row['id'],))
                    elif error.kind=='access':
                        resume_at=finished+86400;retry_at=finished+300
                        db.execute("UPDATE owners SET cooldown=?,status='access_restricted' WHERE id=?",(resume_at,owner['id']))
                        db.execute("UPDATE jobs SET state='retry',next_at=?,error='access' WHERE id=?",(retry_at,row['id']))
                    elif error.kind=='invalid':
                        db.execute("UPDATE jobs SET state='blocked',error='invalid_request' WHERE id=?",(row['id'],))
                        put(db,'status','request_needs_review');put(db,'cooldown',finished+86400)
                    else:
                        attempts=row['attempts']+1;delay=max(RETRY_DELAYS[min(attempts-1,4)],error.retry_after)
                        retry_at=finished+delay
                        db.execute("UPDATE jobs SET state='retry',attempts=?,next_at=?,error='temporary' WHERE id=?",(0 if attempts>=5 else attempts,retry_at,row['id']))
                        failures=int(get(db,'failures'))+1;put(db,'failures',failures)
                        if failures>=5:put(db,'cooldown',finished+max(900,error.retry_after));put(db,'status','service_cooldown')
                    db.execute('UPDATE requests SET finished=?,outcome=?,http_status=?,provider_code=?,reason=?,retry_at=?,account_resume=? WHERE request_id=?',(finished,error.kind,error.status,error.code,error.reason,retry_at,resume_at,request_id))
                if error.kind=='invalid':audit.emit(db,request_id);break
            except BaseException:
                with db:db.execute("UPDATE requests SET outcome='unconfirmed',reason='interrupted',finished=? WHERE request_id=?",(clock(),request_id))
                audit.emit(db,request_id);raise
            audit.emit(db,request_id)
            # No network wait loop: future retries remain in the durable queue for a later run.
    return run_requests

def status(path,now=None):
    now=time.time() if now is None else now
    with closing(connect(path)) as db:
        counts={r[0]:r[1] for r in db.execute('SELECT state,count(*) FROM jobs GROUP BY state')}
        active=json.loads(get(db,'active_accounts','["primary"]'));per_account=[]
        for identity in active:
            state=db.execute('SELECT * FROM owners WHERE id=?',(identity,)).fetchone()
            quota=db.execute('SELECT coalesce(sum(amount),0),min(at) FROM credits WHERE at>? AND account=?',(now-86400,identity)).fetchone()
            until=quota[1]+86400 if quota[0]>=1000 and quota[1] is not None else 0
            per_account.append(dict(id=identity,label=state['label'],state=state['status'],reservedCreditsLast24h=quota[0],remainingCredits=max(0,1000-quota[0]),resumeAfter=max(state['cooldown'],until)))
        retry=db.execute("SELECT min(next_at) FROM jobs WHERE state='retry'").fetchone()[0]
        cooldown=float(get(db,'cooldown'));next_account=min((r['resumeAfter'] for r in per_account if r['resumeAfter']>now),default=0)
        usable=[r for r in per_account if r['remainingCredits']>0 and r['resumeAfter']<=now and r['state']!='credentials_required']
        due=db.execute("SELECT 1 FROM jobs WHERE state IN ('pending','retry','complete') AND next_at<=? LIMIT 1",(now,)).fetchone()
        overall=get(db,'status','ready')
        if per_account and all(r['state']=='credentials_required' for r in per_account):overall='credentials_required'
        elif cooldown<=now and not usable:overall='access_restricted' if all(r['state']=='access_restricted' for r in per_account) else 'quota_cooldown'
        elif cooldown<=now and overall in ('quota_cooldown','service_cooldown','credentials_required'):overall='ready'
        if cooldown>now:resume=cooldown
        elif not usable:resume=next_account or None
        elif due:resume=None
        else:resume=retry
        return dict(schema=SCHEMA,state=overall,areas=counts,totalAreas=sum(counts.values()),
                    priorityAreas=db.execute('SELECT count(*) FROM jobs WHERE priority=0').fetchone()[0],
                    uniqueCells=db.execute('SELECT count(*) FROM cells').fetchone()[0],
                    reservedCreditsLast24h=sum(r['reservedCreditsLast24h'] for r in per_account),remainingCredits=sum(r['remainingCredits'] for r in per_account),
                    activeAccounts=len(per_account),perAccount=per_account,perAccountDailyLimit=1000,
                    availableCredits=sum(r['remainingCredits'] for r in usable) if cooldown<=now else 0,resumeAfter=resume,
                    auditStartedAt=float(get(db,'audit_started_at')),retainedRequestAudits=db.execute('SELECT count(*) FROM requests').fetchone()[0],
                    corridorKm=10,coverageComplete=False,observationAge='Unknown when provider timestamps are absent',
                    checkedAt=now,lastSuccessfulRequest=float(get(db,'last_success')))

def export(path,target):
    with closing(connect(path)) as db,gzip.open(target,'wt',encoding='utf-8',newline='') as dst:
        writer=csv.writer(dst);writer.writerow(HEADER)
        for row in db.execute('SELECT row_json FROM cells ORDER BY key'):writer.writerow(json.loads(row[0]))

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=('plan','migrate','reserve','work','status','export'));p.add_argument('--db',default='data/collector.sqlite');p.add_argument('--run-id');p.add_argument('--count',type=int,default=45)
    args=p.parse_args()
    try:
        if args.command=='plan':plan(args.db,'data/railways.geojson','data/12629-ypr-pune.geojson','data')
        elif args.command=='migrate':initialise(args.db)
        elif args.command=='reserve':print(reserve(args.db,args.run_id,args.count,configured=accounts()))
        elif args.command=='work':print('Requests attempted:',work(args.db,args.run_id,configured=accounts()))
        elif args.command=='export':export(args.db,'data/opencellid-india.csv.gz')
        value=status(args.db);Path('output').mkdir(exist_ok=True);Path('output/status.json').write_text(json.dumps(value,indent=2)+'\n',encoding='utf-8')
        if args.command=='status':print(json.dumps(value,indent=2))
    except CollectionError as error:print(str(error));return 1
    except Exception:print('Collector stopped safely. Check configuration and checkpoint integrity; credentials and provider bodies are not logged.');return 1
    return 0

if __name__=='__main__':raise SystemExit(main())
