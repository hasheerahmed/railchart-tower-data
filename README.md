# RailChart tower data — separate from the website and Android source repositories

This directory is a standalone Git repository, published at [hasheerahmed/railchart-tower-data](https://github.com/hasheerahmed/railchart-tower-data). The Android app lives separately in `D:/railchart-mobile`; the website is not used as the tower-data repository.

## Start here: automatic GitHub collection

**The hosted collector is active.** [Actions](https://github.com/hasheerahmed/railchart-tower-data/actions) collects in paced, bounded batches while the owner's laptop is off. Successful normal batches explicitly dispatch their successor while allowance and unfinished areas remain; recovery wake-ups use minutes 17 and 47 UTC. Each owner is limited to **1,000 requests per rolling 24 hours**, with batches of at most 45 per owner and globally paced sequential calls. The 20-account pool in `OPENCELLID_ACCOUNT_TOKENS` is active: a [connection test on 11 December 2026](https://github.com/hasheerahmed/railchart-tower-data/actions/runs/48639081893) made three requests per account, with all 60 succeeding. [Scheduling diagnosis and priority routes](AUTOMATION-RELIABILITY.md).

**[Data locations, daily audit and 20-token setup](AUDIT-AND-TOKENS.md)** explain the release files and the new `OPENCELLID_ACCOUNT_TOKENS` setting: one token from a distinct account per line. Detailed IST-day CSV/JSONL request audits, fixed error categories, retry links and a complete area inventory are published under `audit-YYYY-MM-DD`. API keys and raw provider messages are excluded. Older calls cannot be reconstructed.

**[Setup and recovery instructions](SETUP-GITHUB.md)** describe checkpoint recovery, quota cooldowns and the daily app database. Initialisation and a subsequent normal remote-checkpoint resume have both passed. [Collector progress](https://github.com/hasheerahmed/railchart-tower-data/releases/tag/collector-state) holds the latest status/checkpoint pointer; [latest](https://github.com/hasheerahmed/railchart-tower-data/releases/tag/latest) holds the app download pointer. Supabase is **not required** and remains unconfigured.

An additional daily watchdog checks at **03:00 IST and every four hours thereafter**. It restarts an idle eligible collector and leaves an active one alone. Daily audit releases contain a completion report that requires real successful requests from every account, rather than marking reserved/failed requests as success. [Daily check and completion rules](AUTOMATION-RELIABILITY.md#daily-completion-check-and-recovery).

The hosted workflow is `.github/workflows/collect-towers.yml`. It replaces the previous seed-only daily workflow. Collection prioritises 12629 Yesvantpur–Pune and then the supplied national geometry, within **10 km on each side**. Initial licensed records, geometry and the precomputed search queue are in `bootstrap`; credentials and private phone observations are excluded. Source provenance is in [DATA-LICENSES.md](DATA-LICENSES.md). The historical/manual setup notes below describe earlier components; follow SETUP-GITHUB.md for the current automatic collector.

## Current data limitation

**Indian MCC 404/405 bulk exports are missing from OpenCellID's current downloads.** The provider's community response confirms India exports are unavailable, although individual API lookups exist. Do not buy a plan or guess a download URL. The April 2023 Kaggle mirror has `Unknown` licence metadata and is not configured, downloaded or bundled. A public redistribution source must have verified permission.

The pipeline supports licensed CSV/CSV.gz input and qualified opt-in crowd coverage. It intentionally fails if neither exists, retaining the last published release. A daily rebuild is not evidence that its input measurements are fresh. Manifest fields distinguish build time and newest source observation. Before a usable source has been collected, no production starter can be bundled. This checkout now has a real but limited India API pilot in ignored local output, documented below; it is not nationwide coverage.

## Optional future crowdsourcing accounts (not needed for API collection)

1. Create an **empty public GitHub repository** called `railchart-tower-data`. Do not use `railchart.in`. The app source can remain in its own separate repository. Send only the repository URL to the coding assistant; no password or token is needed in chat.
2. At `https://supabase.com/dashboard`, create a **Free** project dedicated to tower contributions. Choose an available nearby region and retain its database password privately. Send only the project URL. Supabase free quotas are finite.
3. In Supabase SQL Editor, run both files in `supabase/migrations/` in filename order. The second enables Supabase Cron and schedules hourly retention cleanup; verify its successful runs under Integrations → Cron. Enable Anonymous Sign-ins under Authentication. Retain the provider signup rate limits. The app and SQL add per-contributor/project budgets. CAPTCHA requires a separate client integration before enabling it; this code does not bypass a configured CAPTCHA. Anonymous users are still authenticated identities and are not an exemption from data-handling obligations.
4. Deploy `supabase/functions/tower-upload` with the Supabase CLI (`supabase functions deploy tower-upload --no-verify-jwt`). The function explicitly validates bearer tokens with Supabase Auth. It never trusts client user IDs. Dashboard built-in secrets provide the project URL and anon key; the service-role key is not used by the app or upload function.
5. Add repository **Actions Secrets**: `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`. They are used only by the daily builder to read qualified aggregates and prune expired reports. Do not put the service-role key in the app, repository files, logs or chat.
6. If a licensed seed is available, add `TOWER_SOURCE_URL_1` and optionally `_2` as Actions Secrets, plus Actions Variables `TOWER_SOURCE_NAME` and `TOWER_SOURCE_LICENSE`. Supported licence declarations are CC-BY-SA-4.0 or CC0-1.0. Declaration alone does not prove rights: verify the source first. Leave these absent for a crowd-only pipeline.
7. In the Android repo's `src/tower-config.json`, set `githubRepo` to `OWNER/railchart-tower-data`, `supabaseUrl` to the project URL and `supabasePublishableKey` to its public anon/publishable key. **Never** use a secret/service-role key. Rebuild the app after configuring.
8. Run Actions → Build offline tower atlas → Run workflow. An empty-data failure is expected until there is seed data or qualified crowd coverage; it is not a successful global coverage release.

I will walk through these account screens with you one at a time. The account owner must enter passwords and secret values directly in those services.

## Builder and release

Run `python -m pip install -r requirements.txt`, then `python -m unittest discover -s tests`. A local build accepts:

```
python pipeline/build.py --geometry data/railways.geojson --csv data/licensed-india.csv.gz --radius-km 20 --source-name OpenCellID --source-license CC-BY-SA-4.0
```

Real railway geometry is downloaded from the supplied Railnet geographic-railways endpoint. The spatial index uses projected coordinates for candidate selection and geodesic distance for the final **20 km** filter. The SQLite database stores the full cell identity (including radio/operator), original estimated cell position, candidate track IDs, distance along each track piece and perpendicular offset. One cell can have multiple track candidates. These are geometric possibilities, not proof of a passenger's position or which train they boarded.

The app resolves those candidates against its selected saved journey, caches the mapping, combines eligible serving/neighbour cells and smooths up to five recent readings. It rejects excessively broad/competing evidence, requires repeated evidence before showing substantial backwards movement, and resets continuity after long gaps. Signal strength is only a quality hint. A 20 km collection corridor does not imply 20 km positional accuracy or acceptance of arbitrary off-route phones.

Output: `towers.db`, `towers.db.gz`, `manifest.json`. Publishing creates immutable `atlas-VERSION` Releases, then updates `latest/latest.json`. The file contains a hash, compressed/uncompressed sizes, schema, version and provenance. The Android app bounds downloads, checks hashes and SQLite integrity, and swaps files while preserving the previous usable database. Hashes protect download consistency; trust still rests on the configured HTTPS repository and its write access.

The collector publishes changed saved data after every batch, including multiple batches on the same day. The manifest records `collectorCellCount` and `collectorSha256` so publication can detect corrected coordinates even if the record count is unchanged. Unchanged cell data/geometry is skipped. **Actions → Publish saved tower data → Run workflow** rebuilds from the latest checkpoint without API tokens, quota reservations or OpenCellID requests; a daily 05:37 IST recovery run checks the same publication path. The 10 km spatial/identity checks still apply, so the published record count can be lower than the raw collected count.

Collector recovery wake-ups use minutes 17 and 47 UTC, and successful normal batches dispatch their successor. GitHub can delay/disable scheduled jobs. No free service is promised permanent availability or unlimited resources. Download each device's database only when the version changes; the app checks at most every four hours automatically. Database size is measured, not promised to be 5–15 MB.

## Crowdsourced observations and privacy

Contributions are **off by default** and require a separate affirmative in-app disclosure. Only accurate, recent, non-mock GPS fixes on a matched route are paired with recent serving-cell identities while tracking is visible. Neighbours are used for inference, not automatically treated as confirmed observation sources. No new background location permission is requested.

Reports queue privately on the phone for up to seven days, deduplicated by cell, approximately 100 m spatial bin and day; at most 500 remain queued. Uploads require an app session/online state. The private server has per-contributor quotas, geographic/type/accuracy checks, replay deduplication and no client read permission. Raw reports older than 30 days are removed by an hourly Supabase Cron job, independently of GitHub. A paused project cannot execute cleanup; monitor/resume it and run the prune function before re-enabling uploads. Users can disable uploads, clear the local queue and delete their private server observations. Anonymous authentication is not a promise of anonymity; operators still receive normal network information. Do not claim removing names makes precise location non-sensitive.

Only aggregates supported by **at least 3 contributors, 2 days and 5 reports** in a spatial bin enter releases. Public data contains no contributor IDs, exact observation times or individual journey traces. It describes where a cell was received, not where its antenna stands. GPS mock flags and thresholds reduce bad input; they cannot eliminate determined spoofing or all re-identification risks. Previously downloaded public aggregate releases cannot be recalled. Keep raw submissions and admin keys out of public Actions logs/artifacts.

## Bundled starter

After a **real, licensed, non-test** atlas is available, set `RAILCHART_STARTER_DB` to the generated gzip when building Android. Use `REQUIRE_TOWER_STARTER=1` for a distribution build that promises first-install offline cell coverage. Do not ship test fixtures or an empty database as coverage. The app independently rejects test-only/invalid starters. The user's saved timetable/route is still required for a chosen journey.

## Validation boundaries

Local builder/geometry tests, app inference/privacy tests and Android compilation can run without accounts. Supabase migrations/permissions and hosted release download must additionally be tested against the created project/repository. Physical GPS, SIM/dual-SIM/neighbour availability, actual Indian coverage and battery behaviour require phone testing. These cannot be established with synthetic fixtures.

## OpenCellID API collector (bounded route-area bootstrap)

`pipeline/opencellid.py` collects complete mobile cell identifiers and coarse positions from the documented area API. The key belongs only in ignored `.env` (`OPENCELLID_API_KEY=...`) or a server secret; it is never included in SQLite, manifests, APK assets or logs. India responses have now been verified; the results and their limitations are documented below.

For one explicit small Bengaluru test:

```
python pipeline/opencellid.py --bbox 12.936295120,77.573901943,12.939876457,77.579266361
```

This manual command defaults to one request. `--max-pages` permits at most 20 per explicit run, with pagination checkpoints, identity deduplication and a conservative local rolling 1,000-request/24-hour ledger shared across keys. Provider refusal/timeout stops this manual command without automatic retries. The new hosted worker adds durable retries and cooldowns; do not run manual collectors alongside it against the same account. Provider account use elsewhere also consumes its allowance. Only boxes smaller than 3.9 km² are accepted. This is gradual collection, not an unlimited daily all-India crawler.

Output `data/opencellid-india.csv.gz` feeds the existing builder directly:

```
python pipeline/build.py --geometry data/railways.geojson --csv data/opencellid-india.csv.gz --radius-km 20 --source-name "OpenCellID API" --source-license CC-BY-SA-4.0
```

A failed/empty new query does not fabricate coverage. API download time is kept separate from observation age; missing created/updated timestamps remain zero/unknown. The current provider documentation rounds Indian coordinates to two decimal places; the collector adds 850 m rounding uncertainty to the provider's stated range. These are estimates, not surveyed mast coordinates or a 500 m accuracy promise. Publish/bundle only real verified output, retaining OpenCellID attribution and ShareAlike notices. Daily hosted collection is not enabled by this CLI or by adding a local key.

References: https://docs.opencellid.org/docs/api/cells-in-area and https://docs.opencellid.org/docs/attribution .

## Verified 12629 field-test collection — 10 December 2026

An authenticated OpenCellID area test succeeded for India. The ignored local key is not committed or distributed. The railway service returned and verified the ordered path YPR → TK → ASK → DVG → HVR → UBL → DWR → BGM → MRJ → PUNE, 1,023.297 km. The saved path is `data/12629-ypr-pune.geojson`; it follows railway geometry, not straight lines between stations.

`pipeline/collect_route.py` uses small track-intersecting rectangles (about 1.9 km sides on this route), at most two network requests in flight and two dispatches per second. It checkpoints each rectangle/page, deduplicates full cell identities, respects the shared local 1,000-request rolling allowance across keys, and stops on refusal without repeated retries. Re-running resumes unfinished searches.

```
python pipeline/collect_route.py --route data/12629-ypr-pune.geojson --radio LTE --max-requests 900
```

The completed first pass searched 670 areas using 670 requests; 284 areas returned LTE records and 386 were empty in this dataset. That is not a mobile service coverage map. Five additional NR queries at YPR, UBL, BGM, MRJ and PUNE returned one NR cell at YPR and none at the other four queried boxes. The small Bengaluru bootstrap is also retained. Read `data/12629-collection-summary.json` and `data/12629-NR-station-checks.json` for local results. No received record supplied an observation timestamp; source age is unknown.

This first pass covered track-adjacent query boxes. It did **not** establish continuous coverage, support every SIM, or complete the 20 km outer corridor. That pilot builder retained suitable returned records within 20 km of the verified route. Compile a comparable pilot with `--geometry data/12629-ypr-pune.geojson` and `--source-name "12629 Yesvantpur-Pune pilot - OpenCellID API"`. Do not label the resulting pilot nationwide or fresh. GitHub hosting has since been activated with a **10 km** corridor; the configured Android 0.9.2 client can download new public releases. Supabase contribution hosting remains unconfigured.

For the physical test, save train 12629 and its correct source date in the app while online. Open the saved journey and choose Cell towers. Turn off mobile data and Wi-Fi, keep the SIM radio and Android Location enabled, and grant precise location permission. Airplane mode may disable cell observations. Where an identity is absent or too ambiguous, use GPS; actual SIM availability/coverage and battery behaviour remain to be tested on the train.

## Corridor collection estimate — 10 December 2026

The local calculation in `data/corridor-grid-estimate.json` counts unique non-overlapping ~3.8025 km² rectangles across a union of sampled track buffers, including branches only once. The bounded-memory method samples the supplied geometry at <=500 m and tests geographic distances to rectangle boundaries. It is a planning estimate, not an exact national infrastructure inventory. Its YPR–Pune results agree within 0.6% with the separate vector-buffer calculation.

| Scope | Buffer on each side | Approximate boxes | Minimum days at 1,000/day | Minimum days at approved 5,000/day |
| --- | --- | ---: | ---: | ---: |
| YPR–Pune | 5 km | 3,300 | 4 | 1 |
| YPR–Pune | 10 km | 5,900 | 6 | 2 |
| Supplied national railway geometry | 5 km | 268,000 | 268 | 54 |
| Supplied national railway geometry | 10 km | 445,000 | 445 | 89 |

Counts assume one page per rectangle and need extra requests where more than 50 cells match. For example, the small Bengaluru all-radio query required three pages; the route LTE-only first pass needed one per area. The provider's documented 1,000 daily credits are per user, shared across API keys. A 5,000/day plan requires confirmation/approval rather than assuming extra keys/accounts raise the allowance. Whole-database refreshes need their own ongoing budget. Empty boxes do not establish lack of service, and copying old API observations today does not make their age recent.
