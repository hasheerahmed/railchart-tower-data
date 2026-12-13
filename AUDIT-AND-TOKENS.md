# Where the data and daily reports are saved

Open [GitHub Releases](https://github.com/hasheerahmed/railchart-tower-data/releases). Large datasets are release attachments, not files on the Code tab.

| Purpose | Release | File |
| --- | --- | --- |
| Database the Android app downloads | `atlas-VERSION` | `towers.db.gz` — compressed SQLite; `manifest.json` describes it |
| Pointer to the current app database | `latest` | `latest.json` — its `downloadUrl` points at the immutable database |
| Latest collector status | `collector-state` | `status.json` — counts, each account's quota/cooldown, audit count |
| Pointer to the resumable collector | `collector-state` | `state.json` — points at a `state-RUN-ATTEMPT-finished` release |
| Collector cells, queue, quota and recent request audit | `state-RUN-ATTEMPT-finished` | `collector.state.gz` — decompress to SQLite; this is not the app database |
| Daily request records and missing-area inventory | `audit-YYYY-MM-DD` | Files described below; dates use IST |

The `bootstrap` files on the Code tab are only the original seed. They do not receive the newly collected data. The workflow does not replace the active data with the bootstrap on errors.

## Daily audit files

Each IST day's audit release contains:

- `requests-YYYY-MM-DD.csv.gz`: decompress and open the CSV in a spreadsheet.
- `requests-YYYY-MM-DD.jsonl.gz`: the same request-level evidence as one JSON object per line.
- `summary-YYYY-MM-DD.json`: success/failure totals, accounts and returned/new record counts.
- `areas-YYYY-MM-DD.csv.gz`: every planned rectangle, its corners, completion state, next page offset, retry/error details and priority. Filter for a state other than `complete` to find unfinished areas. Old progress without request-level evidence is explicitly marked.
- `README-YYYY-MM-DD.md`: a short explanation of the report.

Every newly observed attempt records a random request ID, run ID, account alias, all four rectangle bounds and centre, page offset, attempt number, previous request ID for a retry, start/end times, duration, outcome, HTTP status, provider error code, fixed safe reason, returned/accepted/new counts, page completion, next retry and account cooldown. API tokens, complete request URLs and raw provider error messages are excluded because errors can echo credentials. Accepted records are supported Indian GSM/UMTS/LTE/NR records; other returned records can be filtered out. They are logical cells, not a count of physical tower masts.

The request row is committed before transport and updated with the result. Times include milliseconds so pacing can be inspected. The workflow also prints safe `REQUEST_AUDIT` lines before/after transport in Actions. Ordinary failures still publish an audit and checkpoint. A force-killed runner can lose detailed results since its last remote checkpoint: use the Actions log to investigate, leave unconfirmed outcomes uncertain, and resume the unfinished queue. It is not possible to guarantee an outcome for a request interrupted before its response was received.

Calls before this logging update cannot be reconstructed. Their aggregate credits, cell data and queue offsets remain preserved; the new logs do not invent old successes. Per-area page/record counters cover the audit period, not a reconstructed lifetime total. The collector keeps seven days of detailed audit in its checkpoint. Older rows are removed only after their daily release was uploaded successfully and its record count/content hash matches; daily release files remain available. If archiving fails, the local records are retained. The area snapshot is the latest inventory captured when that day's report was published, with `snapshot_ist` identifying capture time. A closed day's historical area snapshot is preserved during later archive retention; it is not a precise midnight reconstruction.

## Add the 20 separate-account tokens

The user confirmed that these are **20 different OpenCellID accounts**. This setting deliberately means one distinct owner per line. Multiple keys from the same person are not extra daily allowances; the legacy JSON key setting still groups those under one owner.

1. Open [New repository secret](https://github.com/hasheerahmed/railchart-tower-data/settings/secrets/actions/new).
2. Use this exact name: **`OPENCELLID_ACCOUNT_TOKENS`**.
3. In the value box, paste the real tokens **one per line**, with no quotes, commas, brackets, numbering or labels. For example, replace each example line with its actual token:

   ```text
   PASTE_REAL_TOKEN_FROM_ACCOUNT_1
   PASTE_REAL_TOKEN_FROM_ACCOUNT_2
   PASTE_REAL_TOKEN_FROM_ACCOUNT_3
   ```

4. Add all 20 lines and click **Add secret**. If the secret already exists, edit its value instead. Never create a public repository file containing tokens or paste them into chat.
5. The next collection run automatically uses the configured accounts. For an immediate run, open [Actions](https://github.com/hasheerahmed/railchart-tower-data/actions) → **Collect railway cell data → Run workflow**, leaving **initialise unticked**.

For a short account connection check, choose **3** under `requests_per_account`; choose **45** for a normal manual batch. Scheduled and continued normal batches default to 45. Three- and ten-request connection checks never continue automatically. All choices still respect each owner's remaining budget/cooldown and the global request pacing.

This new multiline secret takes precedence over the earlier single-key/JSON setting. Each token is shown only as an account alias in reports. A persistent credential-to-owner registry prevents reordering or repeating a known key from resetting its allowance. Replacing an owner's key requires preserving that owner's identity/budget; do not represent two keys from the same owner as two separate contributors.

The GitHub multiline secret now contains 20 working accounts, verified on 11 December 2026. The ignored local `access token.txt` contains only 8 tokens and is not automatically synchronised; the GitHub secret is the operational configuration. Do not upload the local file through GitHub's Code tab.

## Pacing and daily limits

Daily watchdog checks run at **03:00, 07:00, 11:00, 15:00, 19:00 and 23:00 IST**. The same daily audit release contains `completion-YYYY-MM-DD.md` (readable report) and `.json`. A completed marker requires 1,000 actual successes from each active account; failed attempts and reservations are never counted as successful work. See [daily recovery details](AUTOMATION-RELIABILITY.md#daily-completion-check-and-recovery).

- Successful normal batches dispatch a successor while unfinished areas and usable allowance remain. Recovery cron wake-ups use minutes `17,47` UTC (**XX:47 and XX:17 IST**). Continuations stop after 32 successors, zero progress, no due unfinished work, exhausted allowance, or cooldown. No runner sleeps waiting for the next hour. [Scheduling diagnosis](AUTOMATION-RELIABILITY.md).
- Each run reserves **up to 45 credits per account**, clipped by that account's remaining rolling 24-hour allowance. With 20 accounts, that is up to 900 requests in a run, not 20,000 at once.
- Requests are sequential, with at least **0.5 seconds between starts globally**. Account selection rotates fairly. Worker runtime is bounded to 15 minutes; the job timeout is 40 minutes.
- Each account has its own **1,000-credit rolling 24-hour ceiling**. With 20 separate permitted account allowances the combined ceiling is 20,000, not a guarantee that exactly 20,000 will be sent every day. Other account usage, outages, slow responses, interrupted batches and GitHub delays reduce the actual total.
- Failed attempts and retries consume credits. A provider quota refusal pauses that owner for at least 24 hours or the longer `Retry-After`; it does not try another key belonging to the same owner. Other owners can continue. Invalid keys, access restrictions and provider/network errors are tracked separately.
- Credits are reserved in the remote checkpoint before calls begin. Unused reserved credits remain charged conservatively for 24 hours, so a hard crash cannot spend the same allowance twice.
- Unvisited/unfinished areas are processed before old completed-area refreshes. Both 12629 YPR–Pune and 16381 Pune–Kalaburagi have priority 0, with shared boxes deduplicated.

The 20-account pool is active. Its [bounded connection test](https://github.com/hasheerahmed/railchart-tower-data/actions/runs/48639081893) completed successfully: 60 HTTP-200 successful responses across all 20 accounts, with no failed requests in that run. No new initialisation is needed and saving the secret does not start a second concurrent collector; the workflow's concurrency group serialises runs.

## Documentation used for response handling

The collector uses [GET `/cell/getInArea`](https://wiki.opencellid.org/docs/api/cells-in-area) with explicit JSON, small `latmin,lonmin,latmax,lonmax` rectangles, 50-record pages and offsets. A valid empty list is a successful search, not a failure or proof of no mobile service. Error code 1 is not turned into an empty area because it can also mean the endpoint is temporarily unavailable. Codes 2, 3, 5 and 7 distinguish an invalid key, invalid request, server problem and quota exhaustion. Both HTTP status and JSON body are checked. A 403 is an access restriction unless a more specific documented code identifies the cause. Retry-After is respected. [Errors](https://wiki.opencellid.org/docs/api/errors), [limits](https://wiki.opencellid.org/docs/getting-started/access-and-limits).

[Cell position](https://wiki.opencellid.org/docs/api/cell-position) is an individual identity lookup, whereas [cell count](https://wiki.opencellid.org/docs/api/cell-count) only counts community records in a rectangle. Calling count before every area would consume additional credits without downloading its records, so it is not a mandatory extra call. Dense pages and repeated-page failures remain visible in the audit.

[Add measurement](https://wiki.opencellid.org/docs/api/add-measurement) and [CSV upload](https://wiki.opencellid.org/docs/api/upload-csv) submit real observations; they are not download endpoints. This collector does not upload downloaded/coarse positions as new measurements. Future phone contributions require actual, consented observations. Indian read responses are rounded to two decimal places, and missing observation dates remain unknown. Attribution and ShareAlike notices remain in the database and app.
