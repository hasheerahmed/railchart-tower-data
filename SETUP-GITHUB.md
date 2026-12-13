# Run collection while your laptop is off

This project uses GitHub's computers. Your laptop, the RailChart website and Supabase are not required for scheduled cell-data collection.

**Current deployment:** [hasheerahmed/railchart-tower-data](https://github.com/hasheerahmed/railchart-tower-data) is already uploaded, initialised and active. Its first normal remote-checkpoint resume also succeeded. The 20-account pool is stored in `OPENCELLID_ACCOUNT_TOKENS` and was verified on 11 December 2026: all 20 accounts succeeded in a three-request-per-account test. The earlier single credential remains stored but is inactive while the multiline pool is configured. No further initialisation is needed; use an ordinary manual run if needed. The instructions below remain available for recovery or a separate future installation.

## 1. Create the separate repository

Open https://github.com/new. Name it **railchart-tower-data**, choose **Public**, and leave the README, licence and .gitignore checkboxes unchecked. Create it, then share its public URL with the coding assistant. Do not share a password or token.

The prepared source is already in the standalone local Git repository `D:\railchart-tower-data`. Publish this repository, including its `.github` and `bootstrap` folders, to the new remote. Do not upload the website or Android repository, the local `.env`, `data`, `output`, `.venv` or `private` folders. The `.gitignore` already excludes those local folders. Uploading a ZIP as a single file does not install a GitHub workflow; the source must be extracted/committed as repository files. GitHub Desktop can publish the existing local repository if command-line authentication is unavailable.

The workflow must be on the repository's **default branch**. Its branch name may be `main` or the existing `codex/tower-pipeline`; scheduled runs use the default branch.

## 2. Add your secret directly on GitHub

In the new repository open **Settings → Secrets and variables → Actions → New repository secret**.

- Name: `OPENCELLID_API_KEY`
- Secret: the value after `OPENCELLID_API_KEY=` in your local `.env` file. Paste only the token, without the variable name or quotes.

Save it. Never commit the `.env` file or paste this value into chat.

For the user's confirmed separate-account contributors, use **`OPENCELLID_ACCOUNT_TOKENS`**, with one real token per line and one distinct account on each line. It has separate 1,000-credit rolling budgets, fair scheduling and owner-specific cooldowns. See [the full instructions](AUDIT-AND-TOKENS.md). No quotes, commas, brackets or labels are needed. The setting is picked up by the next scheduled/manual run, without reinitialising.

The legacy `OPENCELLID_API_KEYS_JSON` still accepts multiple keys belonging to **one account**, which share one budget and only provide invalid-key replacement. It is not the correct setting for twenty separate contributors. The new multiline setting takes precedence if supplied.

## 3. Activate once

Open **Actions → Collect railway cell data → Run workflow**. On this **first run only**, tick **initialise**, then run it. If GitHub asks whether to enable Actions, enable them for this repository.

Leave initialise unticked for subsequent manual runs. Hourly runs are automatic. A lost or unreadable checkpoint intentionally stops collection instead of silently resetting its quota. Existing immutable checkpoint releases allow recovery.

The initial run imports the supplied public bootstrap, including the previous request history and collected records. It durably reserves at most 45 requests **per owner** before contacting OpenCellID. An early quota refusal pauses that owner for at least 24 hours (or longer if instructed by the provider), while other owners can continue. An invalid secret requires correction; it is not retried indefinitely.

## Where to see progress

- **Actions:** open the latest run for its summary and whether it succeeded.
- **Code → progress.json:** daily counts of completed/search areas and unique cell records.
- **Releases → Collector progress:** `status.json` has the latest batch counts, per-route progress, remaining reserved credits and retry/cooldown time (Unix timestamp).
- **Releases → Latest tower atlas:** `latest.json` points at the validated downloadable database.
- **Releases → Request audit YYYY-MM-DD:** compressed CSV/JSONL for every newly recorded request, an IST-day summary and the full area-state inventory. [Details and file names](AUDIT-AND-TOKENS.md).

No phone movement, traveller identifiers, raw phone observations or API keys are published by this collector. Public cell records are licensed OpenCellID data; queue boxes identify the planned railway search corridor, not a user's location.

## What it does automatically

1. Restores the last saved checkpoint from GitHub Releases; download/hash/schema errors stop safely.
2. Searches non-overlapping rectangles smaller than 4 km² around a **10 km corridor on each side** of the supplied tracks. Trains **12629, Yesvantpur → Pune**, and **16381, Pune → Kalaburagi**, are prioritised equally ahead of the national geometry. Shared boxes retain one job. Pagination includes every radio technology returned by the API.
3. Commits each successful page and its next offset together. Temporary failures use increasing delays (10 seconds, 1 minute, 5 minutes, 15 minutes); after five failures that page waits a day. Retries happen in later scheduled batches when due; no runner waits just to consume time. Five consecutive temporary errors pause the whole service for at least 15 minutes.
4. Accounts for all attempts, including failed requests, within a rolling 1,000-credit allowance **per distinct owner**. Each batch reserves up to 45 credits per owner in the remote checkpoint **before** requests start. All calls are sequential, at most two starts per second globally, with a 15-minute worker deadline. Unused reserved credits are conservatively retained for 24 hours so a crashed runner cannot spend the same allowance twice. Twenty permitted, available accounts provide a combined ceiling of 20,000/day; actual throughput can be lower.
5. Saves progress on normal completion or a handled failure. Even a force-killed run leaves its pre-reserved credits saved; up to one batch of pages may need repeating after a hard crash.
6. On the first successful batch of a new UTC day, or a fresh manual run, builds a validated 10 km SQLite atlas and publishes it under an immutable version. Failed builds retain the previous usable atlas. Completed search boxes become eligible for a new pass after 30 days; this does not make source measurements current.
7. Keeps recent checkpoint snapshots and writes a real daily progress commit. This records repository activity; it is not just a blank keep-alive commit.
8. Successful normal batches explicitly dispatch a successor while usable allowance and due unfinished areas remain, bounded to 32 successors per chain. Recovery wake-ups at minutes 17/47 UTC restart collection after a stopped chain. Connection checks do not continue, and no idle runner waits for the next hour.

The precomputed bootstrap queue uses the supplied geometry snapshot. Future railway additions need a deliberate geometry/queue refresh; it is not an automatically complete national infrastructure inventory. Empty API results do not prove a lack of mobile service. Indian API positions are rounded and records may have no observation timestamp. The app cannot infer reliable coverage for unlisted cells.

## Connecting the Android app

The Android project's `src/tower-config.json` now points at `hasheerahmed/railchart-tower-data`. Install the **0.9.2** test APK to receive hosted updates. Older APKs without this configuration do not discover the new repository automatically. The OpenCellID secret stays on GitHub and never goes into the APK. Supabase is optional for a later, separately enabled opt-in contribution service.

## Service limits

Standard GitHub-hosted runners in public repositories are currently free. GitHub can delay schedules; public schedules can be disabled after 60 days without repository activity. The daily progress commits provide activity when runs are healthy, but disabled Actions, permissions changes or prolonged failures still need attention. This is not a guarantee of uninterrupted free hosting.

Sources: [OpenCellID limits](https://docs.opencellid.org/docs/getting-started/access-and-limits), [API area queries](https://docs.opencellid.org/docs/api/cells-in-area), [API errors](https://docs.opencellid.org/docs/api/errors), [GitHub schedules](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule), [disabled workflows](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows), [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions).
