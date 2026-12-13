"""IST daily success accounting and a read-only four-hour recovery check."""
import json,os,time,traceback
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from pipeline import audit,hosted
from pipeline.automate import connect,get,status
from pipeline.continuation import dispatch_batch

CHECK_TIMES='03:00, 07:00, 11:00, 15:00, 19:00, 23:00 IST'


def progress(path,now=None):
    now=time.time() if now is None else now
    date=audit.day(now);start=datetime.fromisoformat(date).replace(tzinfo=audit.IST).timestamp()
    value=status(path,now)
    with closing(connect(path)) as db:
        active=json.loads(get(db,'active_accounts','["primary"]'))
        totals={identity:Counter() for identity in active}
        for row in db.execute('SELECT account_id,outcome,count(*) AS n FROM requests WHERE started>=? AND started<? GROUP BY account_id,outcome',(start,start+86400)):
            if row['account_id'] in totals:totals[row['account_id']][row['outcome']]=row['n']
        due=db.execute("SELECT 1 FROM jobs WHERE state IN ('pending','retry') AND next_at<=? LIMIT 1",(now,)).fetchone() is not None
        unfinished=db.execute("SELECT count(*) FROM jobs WHERE state!='complete'").fetchone()[0]
        owner_labels={row['id']:row['label'] for row in db.execute('SELECT id,label FROM owners')}
    per_account=[]
    for identity,counts in totals.items():
        uncertain=counts['started']+counts['unconfirmed'];attempts=sum(counts.values());successes=counts['success']
        per_account.append(dict(account=owner_labels.get(identity,identity),successes=successes,failed=attempts-successes-uncertain,unconfirmed=uncertain,attempts=attempts,target=1000))
    target=len(active)*1000;successes=sum(row['successes'] for row in per_account)
    complete=bool(active) and all(row['successes']>=1000 for row in per_account)
    if complete:state='completed'
    elif unfinished==0:state='all_planned_areas_complete'
    elif value['availableCredits']==0:state='waiting_for_allowance_or_cooldown'
    elif not due:state='waiting_for_retry'
    else:state='incomplete'
    return dict(day=date,timezone='Asia/Kolkata',checkedAtIST=audit.stamp(now),state=state,
                label="Today's automation completed" if complete else "Today's success target not yet completed",
                successTargetReached=complete,successTarget=target,successfulRequests=successes,
                failedRequests=sum(row['failed'] for row in per_account),unconfirmedRequests=sum(row['unconfirmed'] for row in per_account),
                attempts=sum(row['attempts'] for row in per_account),activeAccounts=len(active),perAccount=per_account,
                availableRollingCredits=value['availableCredits'],reservedRollingCredits=value['reservedCreditsLast24h'],
                nextEligibleIST=audit.stamp(value['resumeAfter']) if value['resumeAfter'] else None,
                lastSavedRequestIST=audit.stamp(value['lastSuccessfulRequest']),dueUnfinishedAreas=due,
                checkTimes=CHECK_TIMES,
                allowanceNote='Failed attempts and unused crash-safe reservations consume allowance; they are never counted as successes. Limits are rolling 24 hours and do not reset at 03:00.')


def render(value,action=None):
    text=f"# Daily collection — {value['day']} (IST)\n\n**{value['label']}**\n\n"
    text+=f"Successful requests: **{value['successfulRequests']:,} / {value['successTarget']:,}**. Failed: **{value['failedRequests']:,}**. Unconfirmed: **{value['unconfirmedRequests']:,}**.\n\n"
    text+=f"Status: `{value['state']}`. Usable rolling allowance: **{value['availableRollingCredits']:,}**.\n\n"
    if action:text+=f"Watchdog action: **{action}**.\n\n"
    text+=f"Checked: {value['checkedAtIST']}. Last saved successful request: {value['lastSavedRequestIST'] or 'none'}.\n\n"
    text+=f"Scheduled checks: {CHECK_TIMES}. GitHub may delay scheduled starts.\n\n{value['allowanceNote']}\n\n"
    text+='| Account | Successful | Failed | Unconfirmed | Success target |\n| --- | ---: | ---: | ---: | ---: |\n'
    for row in value['perAccount']:text+=f"| {row['account']} | {row['successes']} | {row['failed']} | {row['unconfirmed']} | {row['target']} |\n"
    return text


def publish(path,folder,now=None):
    value=progress(path,now);folder=Path(folder)/value['day'];folder.mkdir(parents=True,exist_ok=True)
    files=[folder/f"completion-{value['day']}.json",folder/f"completion-{value['day']}.md"]
    files[0].write_text(json.dumps(value,indent=2)+'\n',encoding='utf-8');files[1].write_text(render(value),encoding='utf-8')
    for file in files:
        if any(key.encode() in file.read_bytes() for key in hosted.keys()):raise ValueError('Daily report credential scan failed.')
    # publish_audits has already created today's release; closed days are not overwritten.
    hosted.gh('release','upload','audit-'+value['day'],*map(str,files),'--clobber')
    if destination:=os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(destination,'a',encoding='utf-8') as output:output.write('\n'+render(value))
    return value


def recovery_action(value,runs):
    if value['successTargetReached']:return 'completed'
    if value['state']=='all_planned_areas_complete':return 'all_planned_areas_complete'
    if any(run['status']!='completed' for run in runs):return 'already_running_or_queued'
    if value['availableRollingCredits']<=0:return 'waiting_for_allowance_or_cooldown'
    if not value['dueUnfinishedAreas']:return 'waiting_for_retry'
    return 'restart'


def watchdog(path='data/collector.sqlite',now=None):
    hosted.restore()
    value=progress(path,now);repo=os.environ['GITHUB_REPOSITORY']
    result=hosted.gh('api',f'repos/{repo}/actions/workflows/collect-towers.yml/runs?per_page=100')
    runs=json.loads(result.stdout)['workflow_runs'];action=recovery_action(value,runs)
    if action=='restart':dispatch_batch(0);action='collection_restarted'
    # The watchdog never overwrites the shared checkpoint or a newer daily report.
    # Normal batches publish completion reports after saving their actual outcomes.
    print(json.dumps({'day':value['day'],'action':action,'successes':value['successfulRequests'],'target':value['successTarget'],'failed':value['failedRequests'],'unconfirmed':value['unconfirmedRequests'],'availableCredits':value['availableRollingCredits']}))
    if destination:=os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(destination,'a',encoding='utf-8') as output:output.write(render(value,action))
    return action


def main():
    try:watchdog()
    except Exception as error:
        frame=traceback.extract_tb(error.__traceback__)[-1]
        print(f'Daily recovery check stopped safely [{type(error).__name__} at {Path(frame.filename).name}:{frame.lineno}]; no credentials logged.');return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
