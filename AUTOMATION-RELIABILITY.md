# Scheduling diagnosis and two priority corridors — 13 December 2026

## What was established

GitHub's workflow history contained only three `schedule` runs between activation on December 11 IST and inspection at approximately 12:01 IST on December 13. They all succeeded. Missing hourly slots had no queued, failed, or cancelled run in the returned history. The workflow was active on default branch `main`, with the valid cron `23 * * * *`. Recent normal batches used all 900 reserved requests, all twenty configured accounts were usable, and 18,200 credits remained available in the last checkpoint. Neither quota exhaustion, long jobs, an inactive workflow nor a collection exception explains those missing starts.

The demonstrated failure is **delivery of scheduled triggers before collection starts**. GitHub does not expose an internal reason for an event that never produced a run, so a specific infrastructure cause is not claimed. GitHub documents that scheduled runs may be delayed or dropped: [schedule reference](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). Only GitHub Support can confirm its internal event-delivery history.

## Recovery implemented

- Successful normal batches dispatch their successor after saving the checkpoint and audit. GitHub documents `workflow_dispatch` as an exception that creates a run using `GITHUB_TOKEN`: [token documentation](https://docs.github.com/en/actions/concepts/security/github_token). The workflow uses repository-scoped `actions: write`; no extra personal token is stored.
- Recovery cron was refreshed to `17,47 * * * *`, rather than relying on one hourly trigger. This also refreshes the schedule's associated actor to the current authenticated committer. GitHub still cannot guarantee delivery.
- Calls remain sequential, at least 0.5 seconds between starts, with at most 45 reserved credits per account per batch and a 15-minute collection deadline. Shared concurrency prevents overlapping collectors.
- Each continuation restores the checkpoint and preserves every owner's rolling 1,000-credit allowance. A chain stops after 32 successors, exhausted allowance/cooldown, no successful progress, no due unfinished areas, or workflow failure. Three/ten-request checks never continue. No runner sleeps waiting for another hour.
- After every saved batch, atlas freshness is checked against a SHA-256 fingerprint of all saved cell contents and the railway geometry. Newly collected or corrected records trigger publication even on the same day. Quota/audit-only changes do not rebuild unchanged data. The separate **Publish saved tower data** workflow can repair publication without spending OpenCellID credits and has a daily recovery wake-up at 05:37 IST.

## Added 16381 Pune–Kalaburagi

Railnet returned an ordered railway path through PUNE → DD → KWV → SUR → HG → AKOR → KLBG, with 375.593 km of geometry and 1,734 vertices. Its compressed geometry is `bootstrap/16381-pune-klbg.geojson.gz`, with source attribution retained. No straight station-to-station line was substituted.

Restore now upserts this corridor at priority 0 alongside 12629 YPR–Pune. Existing cells, request audits, account credits, completion states and page offsets are retained. Shared boxes are not fetched twice just because two routes use them.

Validation on a copy of the live checkpoint:

| Corridor | Total boxes | Already complete before the new run |
| --- | ---: | ---: |
| 12629 YPR–Pune | 6,455 | 2,588 (40.09%) |
| 16381 Pune–Kalaburagi | 2,507 | 293 (11.69%) |

There are 293 shared boxes, all already complete at this snapshot. Unique prioritised boxes increase from 6,455 to 8,669. Of 2,214 newly prioritised boxes, 2,213 already existed as national jobs and one is newly added. The total queue becomes 484,608 boxes. All 73,730 cell records and credit history were preserved in the validation copy. `collector-state/status.json` now reports each priority route separately.

These percentages describe searched rectangles, not railway kilometres or verified mobile coverage.

## Live recovery proof

[Run 49079880076](https://github.com/hasheerahmed/railchart-tower-data/actions/runs/49079880076) completed successfully with 900 successful requests from twenty accounts. It automatically dispatched [run 49080608464](https://github.com/hasheerahmed/railchart-tower-data/actions/runs/49080608464), rather than waiting for a cron trigger. As of its 12:42 IST checkpoint, 12629 was 54.78% complete and 16381 was 43.48% complete. [Validation details](VALIDATION.md).

## Daily completion check and recovery

The separate **Daily collection completion and recovery check** workflow is scheduled at **03:00, 07:00, 11:00, 15:00, 19:00 and 23:00 IST**. These are best-effort GitHub start times. The 03:00 check starts collection if it is idle and eligible; subsequent checks restart it if it stopped with unfinished work and usable allowance. A collector that is already running or queued is left alone.

This read-only watchdog restores the latest durable snapshot, checks the actual daily request outcomes and active/queued collector runs, and writes a human-readable Actions job summary. It cannot reset account credits, overwrite the shared checkpoint, or overwrite a newer batch's daily report. It needs only GitHub read/dispatch permission and receives no OpenCellID tokens.

After each normal batch, the daily audit release additionally receives `completion-YYYY-MM-DD.json` and `completion-YYYY-MM-DD.md`. **Today's automation completed** is set only when **each of the twenty active accounts has 1,000 audited successful requests in that IST calendar day**. A full attempt allowance with failures or uncertain results does not qualify. Reports expose successful, failed and unconfirmed requests separately, plus the remaining rolling allowance.

Failed requests and crash-safe unused reservations still consume allowance. The provider's rolling 24-hour limits do not reset at 03:00. Consequently, an incomplete day may correctly wait for allowance or a provider cooldown rather than sending forbidden extra retries. If all planned areas have been searched, the report says so instead of wasting calls to reach a numerical target. A full allowance usually takes several hours to process; there is no guaranteed fixed stop time.
