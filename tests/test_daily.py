import io,json,tempfile,unittest
from contextlib import closing,redirect_stdout
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pipeline.automate import initialise,connect,bind_accounts
from pipeline.daily import progress,recovery_action,watchdog,publish


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name);self.path=self.folder/'state.sqlite';initialise(self.path)
        self.now=datetime(2026,12,13,1,30,tzinfo=timezone.utc).timestamp()
        owners=[dict(id='one',label='Account 01',keys=['fixture-one']),dict(id='two',label='Account 02',keys=['fixture-two'])]
        with closing(connect(self.path)) as db:
            bind_accounts(db,owners)
            db.execute("INSERT INTO jobs(id,bbox,priority) VALUES('e6933-1900-3937-867','12,77,12.01,77.01',0)")
            db.commit()
    def tearDown(self):self.tmp.cleanup()
    def add(self,owner,n,outcome='success',at=None):
        with closing(connect(self.path)) as db:
            start=db.execute('SELECT count(*) FROM requests').fetchone()[0]
            db.executemany('INSERT INTO requests(request_id,run_id,account_id,account_label,area_id,bbox,offset,attempt,retry_of,started,finished,outcome) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',[(str(start+i),'1-1',owner,'Account 01','e6933-1900-3937-867','12,77,12.01,77.01',0,1,'',self.now if at is None else at,self.now,outcome) for i in range(n)])
            db.commit()
    def test_success_target_requires_each_account_to_reach_1000(self):
        self.add('one',1000);self.add('two',999)
        value=progress(self.path,self.now);self.assertFalse(value['successTargetReached']);self.assertEqual(value['successfulRequests'],1999)
        self.add('two',1);value=progress(self.path,self.now)
        self.assertTrue(value['successTargetReached']);self.assertEqual(value['state'],'completed');self.assertEqual(value['successTarget'],2000)
    def test_20000_successes_from_twenty_accounts_mark_completed(self):
        with closing(connect(self.path)) as db:
            owners=[dict(id=f'o{i}',label=f'Account {i+1:02d}',keys=[f'fixture-key-{i}']) for i in range(20)]
            bind_accounts(db,owners);db.commit()
        for i in range(20):self.add(f'o{i}',1000)
        value=progress(self.path,self.now)
        self.assertTrue(value['successTargetReached']);self.assertEqual(value['successfulRequests'],20000)
    def test_failed_and_uncertain_requests_never_become_successes_or_completed(self):
        self.add('one',1000);self.add('two',998);self.add('two',1,'temporary');self.add('two',1,'unconfirmed')
        value=progress(self.path,self.now)
        self.assertEqual(value['attempts'],2000);self.assertEqual(value['successfulRequests'],1998)
        self.assertEqual(value['failedRequests'],1);self.assertEqual(value['unconfirmedRequests'],1);self.assertFalse(value['successTargetReached'])
    def test_daily_accounting_uses_ist_midnight_and_excludes_old_or_inactive_accounts(self):
        self.add('one',1,at=datetime(2026,12,12,18,29,59,tzinfo=timezone.utc).timestamp())
        self.add('one',2,at=datetime(2026,12,12,18,30,tzinfo=timezone.utc).timestamp())
        self.add('inactive',5)
        self.assertEqual(progress(self.path,self.now)['successfulRequests'],2)
    def test_reservations_do_not_count_as_success_and_no_allowance_prevents_restart(self):
        with closing(connect(self.path)) as db:
            db.executemany('INSERT INTO credits VALUES(?,1000,?)',[(self.now,'one'),(self.now,'two')]);db.commit()
        value=progress(self.path,self.now)
        self.assertEqual(value['successfulRequests'],0);self.assertFalse(value['successTargetReached']);self.assertEqual(value['availableRollingCredits'],0)
        self.assertEqual(recovery_action(value,[]),'waiting_for_allowance_or_cooldown')
    def test_no_duplicate_when_running_or_queued_and_completed_day_never_restarts(self):
        value=progress(self.path,self.now)
        for state in ('in_progress','queued','waiting'):
            self.assertEqual(recovery_action(value,[{'status':state}]),'already_running_or_queued')
        self.assertEqual(recovery_action(value,[{'status':'completed'}]),'restart')
        value['successTargetReached']=True;self.assertEqual(recovery_action(value,[]),'completed')
    def test_watchdog_restores_and_dispatches_only_when_idle_and_eligible(self):
        with patch('pipeline.daily.hosted.restore') as restore,patch('pipeline.daily.hosted.gh',return_value=SimpleNamespace(stdout='{"workflow_runs":[]}')),patch('pipeline.daily.dispatch_batch') as dispatch,patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/towers'}),redirect_stdout(io.StringIO()):
            self.assertEqual(watchdog(self.path,self.now),'collection_restarted');restore.assert_called_once();dispatch.assert_called_once_with(0)
    def test_watchdog_leaves_active_collector_alone(self):
        with patch('pipeline.daily.hosted.restore'),patch('pipeline.daily.hosted.gh',return_value=SimpleNamespace(stdout='{"workflow_runs":[{"status":"in_progress"}]}')),patch('pipeline.daily.dispatch_batch') as dispatch,patch.dict('os.environ',{'GITHUB_REPOSITORY':'example/towers'}),redirect_stdout(io.StringIO()):
            self.assertEqual(watchdog(self.path,self.now),'already_running_or_queued');dispatch.assert_not_called()
    def test_completion_files_are_truthful_and_do_not_expose_tokens(self):
        self.add('one',1)
        with patch('pipeline.daily.hosted.keys',return_value=['fixture-secret-never-export']),patch('pipeline.daily.hosted.gh') as gh:
            value=publish(self.path,self.folder,self.now)
        body=json.loads((self.folder/value['day']/f"completion-{value['day']}.json").read_text())
        self.assertFalse(body['successTargetReached']);self.assertEqual(body['successfulRequests'],1)
        self.assertIn('completion-2026-12-13.md',' '.join(gh.call_args.args))
        self.assertNotIn('fixture-secret-never-export',json.dumps(body))


if __name__=='__main__':unittest.main()
