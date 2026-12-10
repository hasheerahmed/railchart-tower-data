"""Safe per-request audit, IST daily exports, and bounded local retention."""
import csv,gzip,hashlib,json,time
from collections import Counter
from datetime import datetime,timedelta,timezone
from pathlib import Path

IST=timezone(timedelta(hours=5,minutes=30))
FIELDS=['request_id','run_id','account_id','account_label','area_id','south','west','north','east','centre_lat','centre_lon','offset','attempt','retry_of','started_ist','finished_ist','duration_ms','outcome','http_status','provider_code','reason','received','accepted','new_cells','page_complete','next_retry_ist','account_resume_ist']
OUTCOMES={'started','success','temporary','quota','auth','access','invalid','unconfirmed'}
REASONS={'','service_error','http_error','network_timeout','network_error','unreadable_response','provider_error','oversize_response','invalid_page','repeated_page','interrupted'}

def day(at):return datetime.fromtimestamp(at,IST).date().isoformat()
def stamp(at):return datetime.fromtimestamp(at,IST).isoformat(timespec='milliseconds') if at else ''

def create(db):
    db.execute('''CREATE TABLE IF NOT EXISTS requests(
      request_id TEXT PRIMARY KEY,run_id TEXT NOT NULL,account_id TEXT NOT NULL,account_label TEXT NOT NULL,
      area_id TEXT NOT NULL,bbox TEXT NOT NULL,offset INTEGER NOT NULL,attempt INTEGER NOT NULL,retry_of TEXT NOT NULL,
      started REAL NOT NULL,finished REAL NOT NULL DEFAULT 0,outcome TEXT NOT NULL DEFAULT 'started',
      http_status INTEGER NOT NULL DEFAULT 0,provider_code INTEGER NOT NULL DEFAULT 0,reason TEXT NOT NULL DEFAULT '',
      received INTEGER NOT NULL DEFAULT 0,accepted INTEGER NOT NULL DEFAULT 0,new_cells INTEGER NOT NULL DEFAULT 0,
      page_complete INTEGER NOT NULL DEFAULT 0,retry_at REAL NOT NULL DEFAULT 0,account_resume REAL NOT NULL DEFAULT 0)''')
    db.execute('CREATE INDEX IF NOT EXISTS requests_day ON requests(started)')
    db.execute('CREATE TABLE IF NOT EXISTS audit_archives(day TEXT PRIMARY KEY,records INTEGER NOT NULL,sha256 TEXT NOT NULL,published_at REAL NOT NULL)')

def public_row(row):
    south,west,north,east=map(float,row['bbox'].split(','))
    return dict(zip(FIELDS,[row['request_id'],row['run_id'],row['account_id'],row['account_label'],row['area_id'],south,west,north,east,(south+north)/2,(west+east)/2,row['offset'],row['attempt'],row['retry_of'],stamp(row['started']),stamp(row['finished']),round(max(0,row['finished']-row['started'])*1000) if row['finished'] else 0,row['outcome'],row['http_status'],row['provider_code'],row['reason'],row['received'],row['accepted'],row['new_cells'],bool(row['page_complete']),stamp(row['retry_at']),stamp(row['account_resume'])]))

def emit(db,request_id):
    # Actions stores these safe lines as a second record, including before the transport starts.
    row=db.execute('SELECT * FROM requests WHERE request_id=?',(request_id,)).fetchone()
    print('REQUEST_AUDIT '+json.dumps(public_row(row),separators=(',',':')),flush=True)

def export_day(db,date,folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    start=datetime.fromisoformat(date).replace(tzinfo=IST).timestamp();end=start+86400
    json_path=folder/f'requests-{date}.jsonl.gz';csv_path=folder/f'requests-{date}.csv.gz'
    counts=Counter();owners=Counter();records=0;digest=hashlib.sha256();received=accepted=new_cells=0
    with gzip.open(json_path,'wt',encoding='utf-8',newline='',compresslevel=5) as json_out,gzip.open(csv_path,'wt',encoding='utf-8',newline='',compresslevel=5) as csv_out:
        writer=csv.DictWriter(csv_out,fieldnames=FIELDS);writer.writeheader()
        for row in db.execute('SELECT * FROM requests WHERE started>=? AND started<? ORDER BY started,request_id',(start,end)):
            value=public_row(row);line=json.dumps(value,sort_keys=True,separators=(',',':'))+'\n'
            digest.update(line.encode());json_out.write(line);writer.writerow(value)
            counts[row['outcome']]+=1;owners[row['account_label']]+=1;records+=1
            received+=row['received'];accepted+=row['accepted'];new_cells+=row['new_cells']
    summary=dict(day=date,timezone='Asia/Kolkata',requests=records,outcomes=dict(counts),accounts=dict(owners),returnedRecords=received,acceptedRecords=accepted,newCellIdentities=new_cells,recordSha256=digest.hexdigest(),historicalCallsBeforeAudit='Not reconstructed; see older checkpoint and Actions records',interruptedCalls='started/unconfirmed are not proven failures or successes')
    summary_path=folder/f'summary-{date}.json';summary_path.write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
    report=folder/f'README-{date}.md'
    report.write_text(f"# Request audit — {date} (IST)\n\nRequests recorded: **{records}**. Results: `{dict(counts)}`.\n\nThe CSV and JSONL include request IDs, account aliases, rectangle corners/centre, offsets, retry links, response times, HTTP/provider codes, returned/accepted/new counts, and retry/cooldown times. API keys and raw provider messages are excluded.\n\n`areas-{date}.csv.gz` is the latest full area inventory for this day. `complete` means every API page was searched, not verified mobile-service coverage. Other states expose missing/unfinished areas and their next offsets. Earlier calls cannot be reconstructed. A force-killed runner can lose results after its last checkpoint; consult the safe REQUEST_AUDIT lines in Actions, and never treat an unconfirmed outcome as success.\n",encoding='utf-8')
    return summary,[json_path,csv_path,summary_path,report]

def export_areas(db,date,folder,now=None):
    path=Path(folder)/f'areas-{date}.csv.gz'
    captured=stamp(time.time() if now is None else now)
    with gzip.open(path,'wt',encoding='utf-8',newline='',compresslevel=5) as output:
        writer=csv.writer(output);writer.writerow(['area_id','south','west','north','east','state','next_offset','retry_count','page_attempt','next_attempt_ist','last_error','successful_pages','returned_records','last_success_ist','priority','legacy_progress_without_request_audit','snapshot_ist'])
        for row in db.execute('SELECT * FROM jobs ORDER BY priority,id'):
            legacy=not row['last_success_at'] and (row['state']=='complete' or row['offset']>0)
            writer.writerow([row['id'],*row['bbox'].split(','),row['state'],row['offset'],row['attempts'],row['page_attempt'],stamp(row['next_at']),row['error'],'' if legacy else row['successful_pages'],'' if legacy else row['returned_records'],stamp(row['last_success_at']),row['priority'],legacy,captured])
    return path

def prune_archived(db,now=None):
    cutoff=(time.time() if now is None else now)-7*86400
    # Only finalised rows from a fully archived old day can be removed. Closed-day archives are retained remotely.
    for row in db.execute('SELECT day,records,sha256 FROM audit_archives').fetchall():
        end=datetime.fromisoformat(row['day']).replace(tzinfo=IST).timestamp()+86400
        if end>cutoff:continue
        start=end-86400
        count=db.execute('SELECT count(*) FROM requests WHERE started>=? AND started<?',(start,end)).fetchone()[0]
        pending=db.execute("SELECT count(*) FROM requests WHERE started>=? AND started<? AND outcome='started'",(start,end)).fetchone()[0]
        if count==row['records'] and not pending:
            digest=hashlib.sha256()
            for request in db.execute('SELECT * FROM requests WHERE started>=? AND started<? ORDER BY started,request_id',(start,end)):
                digest.update((json.dumps(public_row(request),sort_keys=True,separators=(',',':'))+'\n').encode())
            if digest.hexdigest()==row['sha256']:db.execute('DELETE FROM requests WHERE started>=? AND started<?',(start,end))
