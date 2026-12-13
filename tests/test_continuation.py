import io,json,tempfile,unittest
from contextlib import closing,redirect_stdout
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pipeline.automate import initialise,connect,plan,put,reserve,status,priority_progress
from pipeline.continuation import decision,start_next,needs_atlas,MAX_DEPTH
from pipeline.grid import tiles


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name);self.path=self.folder/'state.sqlite';initialise(self.path);self.now=200000
        with closing(connect(self.path)) as db:
            db.execute("INSERT INTO jobs(id,bbox,priority) VALUES('e6933-1900-3937-867','12,77,12.01,77.01',0)")
            db.execute("INSERT INTO requests(request_id,run_id,account_id,account_label,area_id,bbox,offset,attempt,retry_of,started,finished,outcome) VALUES('r','1-1','primary','Primary account','e6933-1900-3937-867','12,77,12.01,77.01',0,1,'',199999,200000,'success')")
            db.commit()
    def tearDown(self):self.tmp.cleanup()
    def test_normal_success_continues_but_test_batches_and_depth_limit_stop(self):
        self.assertEqual(decision(self.path,'1-1',0,45,self.now),(True,'unfinished_areas_and_budget'))
        self.assertFalse(decision(self.path,'1-1',0,3,self.now)[0])
        self.assertFalse(decision(self.path,'1-1',MAX_DEPTH,45,self.now)[0])
        for depth in (-1,MAX_DEPTH+1):
            with self.assertRaises(ValueError):decision(self.path,'1-1',depth,45,self.now)
    def test_quota_cooldown_outage_and_no_progress_never_create_busy_loops(self):
        self.assertFalse(decision(self.path,'unknown',0,45,self.now)[0])
        with closing(connect(self.path)) as db:
            db.execute('INSERT INTO credits VALUES(?,1000,?)',(self.now,'primary'));db.commit()
        self.assertFalse(decision(self.path,'1-1',0,45,self.now)[0])
        with closing(connect(self.path)) as db:
            db.execute('DELETE FROM credits');put(db,'cooldown',self.now+10);db.commit()
        self.assertFalse(decision(self.path,'1-1',0,45,self.now)[0])
        with closing(connect(self.path)) as db:
            put(db,'cooldown',0);db.execute('UPDATE jobs SET next_at=?',(self.now+10,));db.commit()
        self.assertFalse(decision(self.path,'1-1',0,45,self.now)[0])
    def test_successor_dispatch_payload_is_bounded_and_uses_fresh_main(self):
        sent=[]
        def fake(*args,**kwargs):
            if '--input' in args:sent.append(json.loads(Path(args[args.index('--input')+1]).read_text()))
            return SimpleNamespace(stdout='main\n',returncode=0)
        with patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/towers'}),patch('pipeline.continuation.gh',side_effect=fake),redirect_stdout(io.StringIO()):
            self.assertTrue(start_next(self.path,'1-1',2,45,self.now))
        self.assertEqual(sent,[{'ref':'main','inputs':{'initialise':False,'requests_per_account':'45','continue_collection':True,'continuation_depth':'3'}}])
    def test_daily_atlas_refresh_does_not_depend_on_a_particular_cron_hour(self):
        now=datetime(2026,12,13,6,tzinfo=timezone.utc).timestamp()
        self.assertTrue(needs_atlas(None,now))
        self.assertTrue(needs_atlas({'builtAt':'2026-12-12T12:00:00Z'},now))
        self.assertFalse(needs_atlas({'builtAt':'2026-12-13T01:00:00Z'},now))
        self.assertTrue(needs_atlas({'builtAt':'2026-12-13T01:00:00Z'},now,True))
        with self.assertRaises(ValueError):needs_atlas({'builtAt':'2026-12-13T01:00:00'},now)
    def test_adding_route_promotes_shared_boxes_without_resetting_progress_or_credits(self):
        def geometry(name,coords):
            path=self.folder/name;path.write_text(json.dumps({'type':'FeatureCollection','features':[{'geometry':{'type':'LineString','coordinates':coords}}]}));return path
        primary=geometry('primary.json',[[77.55,13.02],[77.57,13.04]])
        extra=geometry('extra.json',[[77.55,13.02],[77.80,13.10]])
        path=self.folder/'planned.sqlite';plan(path,primary,primary)
        original={identity for identity,_ in tiles(primary,10)};added={identity for identity,_ in tiles(extra,10)}
        first=next(iter(original))
        reserve(path,'old-run',45,self.now)
        with closing(connect(path)) as db:
            db.execute("UPDATE jobs SET state='complete',next_at=?,offset=0 WHERE id=?",(self.now+86400,first));db.commit()
        plan(path,primary,primary,additional_priority_routes=[extra])
        self.assertEqual(status(path,self.now)['totalAreas'],len(original|added))
        self.assertEqual(status(path,self.now)['reservedCreditsLast24h'],45)
        self.assertEqual(status(path,self.now)['areas']['complete'],1)
        progress=priority_progress(path,{'first':primary,'second':extra})
        self.assertEqual(progress['first']['areas']['missing'],0);self.assertEqual(progress['second']['areas']['missing'],0)
        self.assertEqual(progress['second']['totalAreas'],len(added))
        plan(path,primary,primary,additional_priority_routes=[extra])
        self.assertEqual(status(path,self.now)['totalAreas'],len(original|added))


if __name__=='__main__':unittest.main()
