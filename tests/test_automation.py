import gzip,hashlib,io,json,sqlite3,tempfile,unittest,urllib.error
from unittest.mock import patch
from types import SimpleNamespace
from contextlib import closing
from pathlib import Path
from pipeline.automate import connect,export,initialise,plan,put,reserve,status,work
from pipeline.grid import tiles,FORWARD
from pipeline.hosted import pack,unpack,validate,restore
from pipeline.opencellid import ProviderError,bounds,fetch_page
from tests.test_opencellid import Provider,cell

class Clock:
    def __init__(self):self.now=200000
    def __call__(self):return self.now

class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name);self.db=self.folder/'state.sqlite';initialise(self.db);self.clock=Clock()
        with closing(connect(self.db)) as db:
            db.execute('INSERT INTO jobs(id,bbox,priority) VALUES(?,?,0)',('e6933-1900-3937-867','12.936000000,77.573000000,12.940000000,77.580000000'));db.commit()
    def tearDown(self):self.tmp.cleanup()
    def run_batch(self,run_id,fetcher,count=10):
        reserve(self.db,run_id,count,self.clock());return work(self.db,run_id,['fixture-key'],fetcher,self.clock,min_interval=0)
    def test_early_quota_stops_every_key_and_survives_checkpoint(self):
        calls=[]
        def quota(*args):calls.append(args);raise ProviderError('quota',429,60)
        self.run_batch('1-1',quota)
        self.assertEqual(len(calls),1);self.assertEqual(status(self.db,self.clock())['state'],'quota_cooldown')
        archive=self.folder/'state.gz';meta=pack(self.db,archive,['fixture-key']);other=self.folder/'restored.sqlite';unpack(archive,meta,other)
        self.assertEqual(reserve(other,'2-1',80,self.clock()+3600),0)
        self.assertEqual(status(other,self.clock())['reservedCreditsLast24h'],10)
        with closing(connect(other)) as db:self.assertEqual(db.execute('SELECT state FROM jobs').fetchone()[0],'retry')
    def test_http_200_error_and_retry_after_are_classified_without_leaking_key(self):
        for code,kind in [(7,'quota'),(2,'auth'),(5,'temporary'),(3,'invalid'),(1,'temporary')]:
            with self.assertRaises(ProviderError) as found:fetch_page('secret-fixture','bbox',0,Provider([{'code':code,'error':'secret-fixture'}]))
            self.assertEqual(found.exception.kind,kind);self.assertNotIn('secret-fixture',str(found.exception))
        provider=Provider([urllib.error.HTTPError('https://opencellid.org',503,'secret-fixture',{'Retry-After':'120'},None)])
        with self.assertRaises(ProviderError) as found:fetch_page('secret-fixture','bbox',0,provider)
        self.assertEqual(found.exception.retry_after,120)
        with self.assertRaises(ProviderError) as found:fetch_page('secret-fixture','bbox',0,Provider([{'code':7,'error':'quota','cells':[]}]))
        self.assertEqual(found.exception.kind,'quota')
    def test_retry_same_page_after_restart_and_finish_without_repeating_complete_box(self):
        calls=[]
        def temporary(*args):calls.append(args);raise ProviderError('temporary')
        self.run_batch('1-1',temporary)
        self.assertEqual(len(calls),1)
        with closing(connect(self.db)) as db:
            row=db.execute('SELECT * FROM jobs').fetchone();self.assertEqual(row['attempts'],1);self.assertEqual(row['offset'],0)
        self.clock.now+=9;self.assertEqual(self.run_batch('2-1',lambda *a:self.fail('Too soon')),0)
        self.clock.now+=2
        def good(*args):calls.append(args);return [cell()]
        self.assertEqual(self.run_batch('3-1',good),1);self.assertEqual(calls[0],calls[1])
        self.assertEqual(self.run_batch('4-1',lambda *a:self.fail('Completed area repeated')),0)
        self.assertEqual(status(self.db,self.clock())['uniqueCells'],1)
    def test_retry_limit_parks_failed_page_and_service_outage_cools_down(self):
        def fail(*args):raise ProviderError('temporary')
        for attempt,delay in enumerate((10,60,300,900,86400),1):
            self.run_batch(f'{attempt}-1',fail)
            with closing(connect(self.db)) as db:
                row=db.execute('SELECT * FROM jobs').fetchone();self.assertEqual(row['next_at'],self.clock()+delay)
                self.assertEqual(row['state'],'retry')
            self.clock.now+=delay
        self.assertEqual(status(self.db,self.clock()-86400)['state'],'service_cooldown')
    def test_auth_key_failover_shares_budget_and_does_not_repeat_rejected_credentials(self):
        seen=[]
        def provider(key,*args):
            seen.append(key)
            if key=='bad':raise ProviderError('auth',401)
            return []
        reserve(self.db,'1-1',5,self.clock());work(self.db,'1-1',['bad','good'],provider,self.clock,min_interval=0)
        self.assertEqual(seen,['bad','good']);self.assertEqual(status(self.db,self.clock())['reservedCreditsLast24h'],5)
        with closing(connect(self.db)) as db:db.execute("UPDATE jobs SET state='pending',next_at=0");db.commit()
        self.assertEqual(reserve(self.db,'2-1',5,self.clock(),['bad']),0)
    def test_invalid_request_stops_batch_instead_of_wasting_other_area_calls(self):
        calls=[]
        def invalid(*args):calls.append(args);raise ProviderError('invalid',400)
        self.run_batch('1-1',invalid)
        self.assertEqual(len(calls),1);self.assertEqual(reserve(self.db,'2-1',80,self.clock()+3600),0)
        self.assertEqual(status(self.db,self.clock())['state'],'request_needs_review')
    def test_reserved_credits_survive_hard_crash_and_old_local_usage_is_imported(self):
        reserve(self.db,'1-1',80,self.clock()) # No transport: simulate crash immediately after remote snapshot.
        self.assertEqual(reserve(self.db,'2-1',80,self.clock()),80)
        with closing(connect(self.db)) as db:db.execute('INSERT INTO credits(at,amount) VALUES(?,?)',(self.clock(),840));db.commit()
        self.assertEqual(reserve(self.db,'3-1',80,self.clock()),0)
        with self.assertRaises(ValueError):reserve(self.db,'1-1',80,self.clock())
    def test_pagination_commits_cells_and_offset_together(self):
        offsets=[]
        def provider(key,bbox,offset):offsets.append(offset);return [cell(i) for i in range(50)] if offset==0 else [cell(49),cell(999)]
        self.run_batch('1-1',provider)
        self.assertEqual(offsets,[0,50]);self.assertEqual(status(self.db,self.clock())['uniqueCells'],51)
        export(self.db,self.folder/'cells.gz')
        with gzip.open(self.folder/'cells.gz','rt') as src:self.assertEqual(len(src.readlines()),52)
    def test_repeated_full_page_is_retried_without_skipping(self):
        self.run_batch('1-1',lambda *args:[cell(i) for i in range(50)])
        with closing(connect(self.db)) as db:
            row=db.execute('SELECT * FROM jobs').fetchone();self.assertEqual(row['state'],'retry');self.assertEqual(row['offset'],50)
    def test_checkpoint_corruption_preserves_previous_state_and_rejects_private_tables(self):
        archive=self.folder/'state.gz';meta=pack(self.db,archive,['never-export-this'])
        before=self.db.read_bytes();archive.write_bytes(archive.read_bytes()[:-5])
        with self.assertRaises(ValueError):unpack(archive,meta,self.db)
        self.assertEqual(self.db.read_bytes(),before)
        with closing(connect(self.db)) as db:db.execute('CREATE TABLE raw_phone_observations(user_id TEXT)');db.commit()
        with self.assertRaises(ValueError):pack(self.db,archive)
    def test_secret_check_and_unexpected_columns(self):
        with self.assertRaises(ValueError):pack(self.db,self.folder/'state.gz',['12.936000000'])
        with closing(connect(self.db)) as db:db.execute('ALTER TABLE jobs ADD COLUMN token TEXT');db.commit()
        with self.assertRaises(ValueError):validate(self.db)
    def test_hosted_restore_never_resets_on_network_or_missing_state(self):
        with patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/towers'}):
            for error in ('HTTP 500','HTTP 401','connection timed out'):
                with patch('pipeline.hosted.gh',return_value=SimpleNamespace(returncode=1,stderr=error)),patch('pipeline.hosted.unpack') as un:
                    with self.assertRaises(RuntimeError):restore(initialise=True)
                    un.assert_not_called()
            with patch('pipeline.hosted.gh',return_value=SimpleNamespace(returncode=1,stderr='HTTP 404')),patch('pipeline.hosted.unpack') as un:
                with self.assertRaises(RuntimeError):restore(initialise=False)
                un.assert_not_called()
    def test_initialisation_cannot_override_a_previous_cloud_snapshot(self):
        missing=SimpleNamespace(returncode=1,stderr='HTTP 404')
        existing=SimpleNamespace(returncode=0,stdout=json.dumps([{'tag_name':'state-123-1-finished'}]))
        with patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/towers'}),patch('pipeline.hosted.gh',side_effect=[missing,existing]),patch('pipeline.hosted.unpack') as un:
            with self.assertRaises(RuntimeError):restore(initialise=True)
            un.assert_not_called()
    def test_grid_covers_corridor_uses_small_nonoverlapping_boxes_and_reuses_route_jobs(self):
        geo=self.folder/'geometry.json';geo.write_text(json.dumps({'type':'FeatureCollection','features':[{'geometry':{'type':'LineString','coordinates':[[77.55,13.02],[77.57,13.04]]}}]}))
        rows=list(tiles(geo,10));self.assertGreater(len(rows),80);self.assertEqual(len(rows),len(set(x[0] for x in rows)))
        for identity,bbox in rows:self.assertEqual(bounds(bbox),bbox)
        # A point about 9 km east is covered, well away from the centreline.
        self.assertTrue(any(float(b.split(',')[0])<=13.03<=float(b.split(',')[2]) and float(b.split(',')[1])<=77.64<=float(b.split(',')[3]) for _,b in rows))
        new=self.folder/'planned.sqlite';legacy=self.folder/'legacy';legacy.mkdir()
        (legacy/'opencellid-budget.json').write_text(json.dumps({'fingerprint':[self.clock()]*678}))
        plan(new,geo,geo,legacy)
        self.assertEqual(status(new,self.clock())['totalAreas'],len(rows));self.assertEqual(status(new,self.clock())['reservedCreditsLast24h'],678)
        plan(new,geo,geo,legacy)
        self.assertEqual(status(new,self.clock())['reservedCreditsLast24h'],678)

if __name__=='__main__':unittest.main()
