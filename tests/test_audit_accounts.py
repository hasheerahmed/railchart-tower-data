import csv,gzip,io,json,sqlite3,tempfile,unittest,urllib.error
from contextlib import closing,redirect_stdout,chdir
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pipeline import audit
from pipeline.automate import accounts,bind_accounts,connect,initialise,reserve,status,work
from pipeline.hosted import pack,unpack,validate,publish_audits,restore,state_releases
from pipeline.opencellid import ProviderError,normalise,fetch_page
from tests.test_opencellid import cell,Provider

class AuditAccounts(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name);self.path=self.folder/'state.sqlite';initialise(self.path)
        self.now=datetime(2026,12,10,18,31,tzinfo=timezone.utc).timestamp()
        self.owners=[dict(id='owner_a',label='Account 01',keys=['fixture-account-a-key']),dict(id='owner_b',label='Account 02',keys=['fixture-account-b-key'])]
        self.add_jobs(3)
    def tearDown(self):self.tmp.cleanup()
    def add_jobs(self,n):
        with closing(connect(self.path)) as db:
            db.executemany('INSERT OR IGNORE INTO jobs(id,bbox,priority) VALUES(?,?,0)',((f'e6933-1900-3937-{867+i}','12.936000000,77.573000000,12.940000000,77.580000000') for i in range(n)));db.commit()
    def clock(self):return self.now
    def batch(self,run,fetcher,configured=None,count=10,**kwargs):
        configured=configured or self.owners
        reserve(self.path,run,count,self.now,configured=configured)
        with redirect_stdout(io.StringIO()) as output:
            result=work(self.path,run,fetcher=fetcher,clock=self.clock,configured=configured,min_interval=kwargs.pop('min_interval',0),**kwargs)
        return result,output.getvalue()
    def test_twenty_accounts_reach_20000_reserved_credits_but_never_exceed_each_limit(self):
        owners=[dict(id=f'owner_{i}',label=f'Account {i+1:02d}',keys=[f'fixture-account-key-{i:02d}']) for i in range(20)]
        amounts=[reserve(self.path,f'{i}-1',45,self.now,configured=owners) for i in range(1,25)]
        self.assertEqual(amounts[:22],[900]*22);self.assertEqual(amounts[22:], [200,0])
        value=status(self.path,self.now);self.assertEqual(value['activeAccounts'],20);self.assertEqual(value['reservedCreditsLast24h'],20000)
        self.assertTrue(all(row['remainingCredits']==0 for row in value['perAccount']))
        with closing(connect(self.path)) as db:self.assertTrue(all(row[0]==1000 for row in db.execute('SELECT sum(amount) FROM credits GROUP BY account')))
    def test_tokens_are_one_per_account_and_reordering_never_resets_budgets(self):
        with patch.dict('os.environ',{'OPENCELLID_ACCOUNT_TOKENS':'fixture-token-0001\nfixture-token-0002\nfixture-token-0001'}):
            first=accounts();self.assertEqual(len(first),2)
            reserve(self.path,'1-1',45,self.now,configured=first)
        with patch.dict('os.environ',{'OPENCELLID_ACCOUNT_TOKENS':'fixture-token-0002\nfixture-token-0001'}):
            reserve(self.path,'2-1',45,self.now,configured=accounts())
        self.assertEqual([r['reservedCreditsLast24h'] for r in status(self.path,self.now)['perAccount']],[90,90])
        with patch.dict('os.environ',{'OPENCELLID_ACCOUNT_TOKENS':'["fixture-secret-token"]'}):
            with self.assertRaises(Exception) as found:accounts()
            self.assertNotIn('fixture-secret-token',str(found.exception))
    def test_legacy_json_keys_still_share_one_account(self):
        with patch.dict('os.environ',{'OPENCELLID_ACCOUNT_TOKENS':'','OPENCELLID_API_KEYS_JSON':'["fixture-a","fixture-b"]'}):
            configured=accounts();self.assertEqual(len(configured),1);self.assertEqual(len(configured[0]['keys']),2)
    def test_early_quota_pauses_only_that_owner_without_trying_its_second_key(self):
        owners=[dict(self.owners[0],keys=['exhausted-owner-key','same-owner-other-key']),self.owners[1]];seen=[]
        def fetch(key,*args):
            seen.append(key)
            if key=='exhausted-owner-key':raise ProviderError('quota',429,60,7,'provider_error')
            return []
        _,output=self.batch('1-1',fetch,owners)
        self.assertEqual(seen.count('exhausted-owner-key'),1);self.assertNotIn('same-owner-other-key',seen)
        self.assertEqual(seen.count('fixture-account-b-key'),2)
        value=status(self.path,self.now);first=next(r for r in value['perAccount'] if r['id']=='owner_a')
        self.assertGreaterEqual(first['resumeAfter'],self.now+86400)
        self.assertLess(value['resumeAfter'],self.now+86400)
        self.assertNotIn('exhausted-owner-key',output)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM requests WHERE outcome='quota'").fetchone()[0],1)
    def test_call_starts_are_paced_and_accounts_are_scheduled_fairly(self):
        starts=[];owners=[]
        def fetch(key,*args):starts.append(self.now);owners.append(key);self.now+=.1;return []
        def sleep(seconds):self.now+=seconds
        self.batch('1-1',fetch,min_interval=.5,sleep=sleep)
        self.assertEqual(len(starts),3)
        self.assertTrue(all(b-a>=.4999 for a,b in zip(starts,starts[1:])))
        self.assertEqual(owners[:2],['fixture-account-a-key','fixture-account-b-key'])
    def test_retry_audit_has_coordinates_codes_chain_timing_and_new_cell_counts(self):
        with closing(connect(self.path)) as db:db.execute("DELETE FROM jobs WHERE id!='e6933-1900-3937-867'");db.commit()
        def fail(*args):self.now+=1;raise ProviderError('temporary',500,0,5,'provider_error')
        self.batch('1-1',fail,[self.owners[0]])
        self.now+=11;self.batch('2-1',lambda *args:[cell()],[self.owners[0]])
        with closing(connect(self.path)) as db:
            rows=db.execute('SELECT * FROM requests ORDER BY started').fetchall();self.assertEqual(len(rows),2)
            self.assertEqual(rows[1]['retry_of'],rows[0]['request_id']);self.assertEqual(rows[1]['attempt'],2)
            self.assertEqual(rows[0]['provider_code'],5);self.assertEqual(rows[0]['http_status'],500)
            summary,files=audit.export_day(db,'2026-12-11',self.folder/'audit')
        self.assertEqual(summary['outcomes'],{'temporary':1,'success':1})
        with gzip.open(next(path for path in files if path.name.endswith('.csv.gz')),'rt') as src:csv_rows=list(csv.DictReader(src))
        self.assertEqual(float(csv_rows[0]['south']),12.936);self.assertEqual(csv_rows[0]['duration_ms'],'1000')
        self.assertEqual(csv_rows[1]['new_cells'],'1');self.assertTrue(csv_rows[0]['next_retry_ist'])
        self.assertTrue(all('fixture-account' not in path.read_text() for path in files if path.suffix!='.gz'))
    def test_interrupted_call_is_unconfirmed_not_a_fake_success(self):
        def interrupted(*args):raise RuntimeError('never log this provider message')
        with self.assertRaises(RuntimeError):self.batch('1-1',interrupted,[self.owners[0]])
        with closing(connect(self.path)) as db:
            row=db.execute('SELECT * FROM requests').fetchone();self.assertEqual(row['outcome'],'unconfirmed')
            self.assertEqual(row['http_status'],0);self.assertEqual(row['reason'],'interrupted')
    def test_empty_success_and_error_in_200_have_different_outcomes(self):
        self.assertEqual(fetch_page('fixture','bbox',0,Provider([{'count':0,'cells':[]}])),[])
        with self.assertRaises(ProviderError) as found:fetch_page('fixture','bbox',0,Provider([{'code':7,'error':'fixture'}]))
        self.assertEqual(found.exception.kind,'quota');self.assertEqual(found.exception.code,7)
        with self.assertRaises(ProviderError) as found:fetch_page('fixture','bbox',0,Provider([{'code':1,'error':'temporarily unavailable'}]))
        self.assertEqual(found.exception.kind,'temporary')
    def test_lte_nr_use_tac_and_keep_full_cell_id(self):
        row=dict(cell(),radio='NR',lac=0,tac=1234,cellid=12345678901)
        result=normalise(row);self.assertEqual(result[3],1234);self.assertEqual(result[4],12345678901)
        row['tac']='0';row['lac']=4321;self.assertEqual(normalise(row)[3],4321)
    def test_documented_errors_and_http_restrictions_do_not_become_empty_results(self):
        for code,kind in [(1,'temporary'),(2,'auth'),(3,'invalid'),(5,'temporary'),(7,'quota')]:
            with self.assertRaises(ProviderError) as result:fetch_page('fixture','bbox',0,Provider([{'error':'never print fixture secret','code':code}]))
            self.assertEqual(result.exception.kind,kind);self.assertEqual(result.exception.code,code)
        with self.assertRaises(ProviderError) as result:fetch_page('fixture','bbox',0,Provider([urllib.error.HTTPError('https://opencellid.org',403,'restricted',{},io.BytesIO(b'forbidden'))]))
        self.assertEqual(result.exception.kind,'access')
        with self.assertRaises(ProviderError) as result:fetch_page('fixture','bbox',0,Provider([urllib.error.HTTPError('https://opencellid.org',403,'restricted',{},io.BytesIO(b'{"code":2,"error":"fixture"}'))]))
        self.assertEqual(result.exception.kind,'auth')
    def test_unvisited_national_areas_are_not_starved_by_pilot_refreshes(self):
        with closing(connect(self.path)) as db:
            db.execute("UPDATE jobs SET state='complete',priority=0,next_at=0 WHERE id='e6933-1900-3937-867'")
            db.execute("UPDATE jobs SET priority=1 WHERE id!='e6933-1900-3937-867'");db.commit()
        self.batch('1-1',lambda *args:[],[self.owners[0]],count=1)
        with closing(connect(self.path)) as db:self.assertNotEqual(db.execute('SELECT area_id FROM requests').fetchone()[0],'e6933-1900-3937-867')
    def test_eligible_retry_is_not_postponed_until_all_new_areas_finish(self):
        with closing(connect(self.path)) as db:
            db.execute("UPDATE jobs SET state='retry',attempts=1,next_at=0 WHERE id='e6933-1900-3937-867'");db.commit()
        self.batch('1-1',lambda *args:[],[self.owners[0]],count=1)
        with closing(connect(self.path)) as db:self.assertEqual(db.execute('SELECT area_id FROM requests').fetchone()[0],'e6933-1900-3937-867')
    def test_checkpoint_lookup_paginates_even_with_many_daily_releases(self):
        listing='state-1-1-finished\t2026-12-10T00:00:00Z\nstate-2-1-finished\t2026-12-11T00:00:00Z\n'
        with patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/towers'}),patch('pipeline.hosted.gh',return_value=SimpleNamespace(stdout=listing)) as call:
            rows=state_releases();self.assertEqual(rows[0][0],'state-2-1-finished');self.assertIn('--paginate',call.call_args.args)
    def test_unsupported_rows_do_not_trigger_a_false_repeated_page(self):
        with closing(connect(self.path)) as db:db.execute("DELETE FROM jobs WHERE id!='e6933-1900-3937-867'");db.commit()
        def fetch(key,bbox,offset):return [cell(i+offset,310) for i in range(50)] if offset<100 else []
        self.batch('1-1',fetch,[self.owners[0]],count=3)
        with closing(connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT state FROM jobs').fetchone()[0],'complete')
            self.assertEqual(db.execute("SELECT count(*) FROM requests WHERE outcome='success'").fetchone()[0],3)
    def test_ist_day_boundary_uses_request_start_day(self):
        self.now=datetime(2026,12,10,18,29,59,tzinfo=timezone.utc).timestamp()
        def fetch(*args):self.now+=2;return []
        self.batch('1-1',fetch,[self.owners[0]],count=1)
        with closing(connect(self.path)) as db:
            summary,files=audit.export_day(db,'2026-12-10',self.folder/'audit')
        self.assertEqual(summary['requests'],1)
        with gzip.open(files[0],'rt') as src:row=json.loads(src.readline())
        self.assertIn('2026-12-11',row['finished_ist']);self.assertIn('2026-12-10',row['started_ist'])
    def test_daily_archive_and_area_inventory_are_uploaded_before_local_pruning(self):
        self.batch('1-1',lambda *args:[],[self.owners[0]],count=1)
        calls=[]
        def gh(*args,**kwargs):calls.append(args);return SimpleNamespace(returncode=1 if args[:2]==('release','view') else 0)
        with patch('pipeline.hosted.gh',side_effect=gh),patch('pipeline.hosted.keys',return_value=['fixture-only-key']):publish_audits(self.path,self.folder/'published',self.now)
        self.assertTrue(any('areas-2026-12-11.csv.gz' in ' '.join(args) for args in calls))
        with closing(connect(self.path)) as db:self.assertEqual(db.execute('SELECT records FROM audit_archives').fetchone()[0],1)
    def test_failed_archive_does_not_mark_audit_as_published(self):
        self.batch('1-1',lambda *args:[],[self.owners[0]],count=1)
        def gh(*args,**kwargs):
            if args[:2]==('release','upload'):raise RuntimeError('Upload failed')
            return SimpleNamespace(returncode=0)
        with patch('pipeline.hosted.gh',side_effect=gh),patch('pipeline.hosted.keys',return_value=['fixture-only-key']):
            with self.assertRaises(RuntimeError):publish_audits(self.path,self.folder/'published',self.now)
        with closing(connect(self.path)) as db:self.assertEqual(db.execute('SELECT count(*) FROM audit_archives').fetchone()[0],0)
    def test_retention_does_not_overwrite_a_closed_days_historical_area_snapshot(self):
        self.batch('1-1',lambda *args:[],[self.owners[0]],count=1)
        calls=[]
        def gh(*args,**kwargs):calls.append(args);return SimpleNamespace(returncode=0)
        with patch('pipeline.hosted.gh',side_effect=gh),patch('pipeline.hosted.keys',return_value=['fixture-only-key']):
            publish_audits(self.path,self.folder/'published',self.now)
            calls.clear();publish_audits(self.path,self.folder/'published',self.now+9*86400)
        self.assertFalse(any('areas-2026-12-11.csv.gz' in ' '.join(args) for args in calls))
        with closing(connect(self.path)) as db:self.assertEqual(db.execute('SELECT count(*) FROM requests').fetchone()[0],0)
    def test_only_unchanged_verified_old_audits_are_pruned(self):
        self.now-=10*86400;self.batch('1-1',lambda *args:[],[self.owners[0]],count=1)
        date=audit.day(self.now)
        with closing(connect(self.path)) as db:
            summary,_=audit.export_day(db,date,self.folder/'old')
            db.execute('INSERT INTO audit_archives VALUES(?,?,?,?)',(date,1,'0'*64,self.now));db.commit()
            audit.prune_archived(db,self.now+11*86400);self.assertEqual(db.execute('SELECT count(*) FROM requests').fetchone()[0],1)
            db.execute('UPDATE audit_archives SET sha256=?',(summary['recordSha256'],));db.commit()
            audit.prune_archived(db,self.now+11*86400);self.assertEqual(db.execute('SELECT count(*) FROM requests').fetchone()[0],0)
    def test_v2_checkpoint_roundtrip_preserves_request_audit_and_account_quota(self):
        self.batch('1-1',lambda *args:[],count=1)
        archive=self.folder/'state.gz';manifest=pack(self.path,archive,['fixture-account-a-key','fixture-account-b-key'])
        self.assertEqual(manifest['schema'],2);other=self.folder/'restored.sqlite';unpack(archive,manifest,other)
        self.assertEqual(status(other,self.now)['activeAccounts'],2)
        with closing(connect(other)) as db:self.assertEqual(db.execute('SELECT count(*) FROM requests').fetchone()[0],2)
    def test_hosted_restore_downloads_checkpoint_copies_geometry_and_initialises_schema(self):
        archive=self.folder/'state.gz';manifest=pack(self.path,archive);manifest['tag']='state-123-1-finished'
        workspace=self.folder/'checkout';(workspace/'bootstrap').mkdir(parents=True)
        geo=b'{"type":"FeatureCollection","features":[{"geometry":{"type":"LineString","coordinates":[[77.55,13.02],[77.57,13.04]]}}]}'
        for name in ('railways.geojson','12629-ypr-pune.geojson'):(workspace/'bootstrap'/(name+'.gz')).write_bytes(gzip.compress(geo))
        def gh(*args,**kwargs):
            if args[:2]==('release','download'):
                destination=Path(args[args.index('--dir')+1]);pattern=args[args.index('--pattern')+1]
                (destination/pattern).write_bytes(json.dumps(manifest).encode() if pattern=='state.json' else archive.read_bytes())
            return SimpleNamespace(returncode=0,stdout='{}')
        with chdir(workspace),patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/towers'}),patch('pipeline.hosted.gh',side_effect=gh):
            restore()
            self.assertEqual(status('data/collector.sqlite',self.now)['schema'],2)
            self.assertEqual(Path('data/railways.geojson').read_bytes(),geo)
    def test_v1_migration_keeps_old_cells_offsets_and_quota_without_fabricating_audits(self):
        old=self.folder/'legacy.sqlite'
        with closing(sqlite3.connect(old)) as db:
            db.executescript('''PRAGMA user_version=1;
            CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE jobs(id TEXT PRIMARY KEY,bbox TEXT,priority INTEGER,offset INTEGER,state TEXT,attempts INTEGER,next_at REAL,error TEXT,page_hash TEXT);
            CREATE TABLE cells(key TEXT PRIMARY KEY,row_json TEXT);
            CREATE TABLE credits(at REAL,amount INTEGER);
            CREATE TABLE reservations(id TEXT PRIMARY KEY,created REAL,allowance INTEGER,used INTEGER);
            CREATE TABLE invalid_keys(fingerprint TEXT PRIMARY KEY);''')
            db.execute("INSERT INTO jobs VALUES('e6933-1900-3937-867','12.936,77.573,12.940,77.580',0,150,'pending',0,0,'','')")
            db.execute('INSERT INTO cells VALUES(?,?)',('LTE:404:45:10:123',json.dumps(normalise(cell()))))
            db.execute('INSERT INTO credits VALUES(?,678)',(self.now,));db.commit()
        archive=self.folder/'legacy.gz';manifest=pack(old,archive);self.assertEqual(manifest['schema'],1)
        restored=self.folder/'migrated.sqlite';unpack(archive,manifest,restored);initialise(restored);validate(restored)
        value=status(restored,self.now);self.assertEqual(value['uniqueCells'],1);self.assertEqual(value['reservedCreditsLast24h'],678);self.assertEqual(value['retainedRequestAudits'],0)
        with closing(connect(restored)) as db:self.assertEqual(db.execute('SELECT offset FROM jobs').fetchone()[0],150)

if __name__=='__main__':unittest.main()
