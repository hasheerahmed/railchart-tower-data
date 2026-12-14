import io,json,tempfile,unittest
from contextlib import closing,redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pipeline.automate import initialise,connect,plan,put,reserve,status,priority_progress
from pipeline.continuation import collector_source,decision,start_next,needs_atlas,refresh_atlas,MAX_DEPTH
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
    def test_same_day_new_and_corrected_cells_refresh_but_quota_changes_do_not(self):
        geo=self.folder/'rail.json';geo.write_text('{"type":"LineString","coordinates":[[77,13],[77.1,13]]}')
        row=['LTE',404,1,1,2,0,77.05,13.01,1000,1,1,0,0,0]
        with closing(connect(self.path)) as db:
            db.execute('INSERT INTO cells VALUES(?,?)',('LTE:404:1:1:2',json.dumps(row)));db.commit()
        source=collector_source(self.path,geo)
        meta=dict(builtAt='2026-12-14T01:00:00Z',collectorSha256=source['sha256'],collectorCellCount=source['cellCount'])
        self.assertFalse(needs_atlas(meta,source))
        self.assertTrue(needs_atlas(None,source))
        self.assertTrue(needs_atlas({'builtAt':meta['builtAt']},source))
        self.assertTrue(needs_atlas(meta,source,True))
        with closing(connect(self.path)) as db:
            put(db,'cooldown',999999);db.commit()
        self.assertEqual(collector_source(self.path,geo),source)
        row[6]=77.06
        with closing(connect(self.path)) as db:
            db.execute('UPDATE cells SET row_json=?',(json.dumps(row),));db.commit()
        corrected=collector_source(self.path,geo)
        self.assertEqual(corrected['cellCount'],source['cellCount'])
        self.assertTrue(needs_atlas(meta,corrected))
        with closing(connect(self.path)) as db:
            row[4]=3;db.execute('INSERT INTO cells VALUES(?,?)',('LTE:404:1:1:3',json.dumps(row)));db.commit()
        added=collector_source(self.path,geo);self.assertEqual(added['cellCount'],2);self.assertTrue(needs_atlas(meta,added))
        geo.write_text('{"type":"LineString","coordinates":[[77,13],[77.2,13]]}')
        self.assertNotEqual(collector_source(self.path,geo)['sha256'],added['sha256'])
    def test_refresh_builds_from_all_saved_cells_and_records_source_inside_database(self):
        from contextlib import chdir
        import sqlite3
        geo=self.folder/'rail.json';geo.write_text('{"type":"LineString","coordinates":[[77,13],[77.1,13]]}')
        with closing(connect(self.path)) as db:
            for cell in (2,3):
                row=['LTE',404,1,1,cell,0,77.05,13.01,1000,1,1,0,0,0]
                db.execute('INSERT INTO cells VALUES(?,?)',(f'LTE:404:1:1:{cell}',json.dumps(row)))
            db.commit()
        source=collector_source(self.path,geo)
        with chdir(self.folder),patch('pipeline.continuation.atlas_due',return_value=True),patch('pipeline.hosted.publish') as publish,redirect_stdout(io.StringIO()):
            self.assertTrue(refresh_atlas(path=self.path,geometry=geo))
            publish.assert_called_once()
        manifest=json.loads((self.folder/'output/manifest.json').read_text())
        self.assertEqual(manifest['cellCount'],2);self.assertEqual(manifest['collectorCellCount'],2)
        self.assertEqual(manifest['collectorSha256'],source['sha256'])
        with closing(sqlite3.connect(self.folder/'output/towers.db')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cells').fetchone()[0],2)
            self.assertEqual(json.loads(db.execute("SELECT value FROM metadata WHERE key='collectorSha256'").fetchone()[0]),source['sha256'])
        with patch('pipeline.continuation.atlas_due',return_value=False),patch('pipeline.hosted.publish') as publish,redirect_stdout(io.StringIO()):
            self.assertFalse(refresh_atlas(path=self.path,geometry=geo));publish.assert_not_called()
    def test_failed_release_upload_does_not_advance_the_app_pointer(self):
        from contextlib import chdir
        from pipeline.hosted import publish
        out=self.folder/'output';out.mkdir();(out/'manifest.json').write_text('{"version":"fixture"}')
        with chdir(self.folder),patch('pipeline.hosted.gh',side_effect=RuntimeError('upload failed')) as gh:
            with self.assertRaises(RuntimeError):publish()
        self.assertEqual(gh.call_count,1)
        self.assertEqual(gh.call_args.args[:2],('release','create'))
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
