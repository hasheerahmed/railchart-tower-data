# RailChart tower data — separate from the website and Android source repositories

This directory is a standalone Git repository. The Android app lives in `D:/railchart-mobile`; the website is not used as the tower-data repository. No cloud resources or live deployments have been created by these files.

## Current data limitation

**Indian MCC 404/405 bulk exports are missing from OpenCellID's current downloads.** The provider's community response confirms India exports are unavailable, although individual API lookups exist. Do not buy a plan or guess a download URL. The April 2023 Kaggle mirror has `Unknown` licence metadata and is not configured, downloaded or bundled. A public redistribution source must have verified permission.

The pipeline supports licensed CSV/CSV.gz input and qualified opt-in crowd coverage. It intentionally fails if neither exists, retaining the last published release. A daily rebuild is not evidence that its input measurements are fresh. Manifest fields distinguish build time and newest source observation. Until a real licensed seed or enough qualified crowd coverage exists, there is no production starter database to bundle.

## Accounts needed, in order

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

The workflow is scheduled at 08:15 IST (02:45 UTC); GitHub can delay/disable scheduled jobs. No free service is promised permanent availability or unlimited resources. Download each device's database only when the version changes; the app checks at most every four hours automatically. Database size is measured, not promised to be 5–15 MB.

## Crowdsourced observations and privacy

Contributions are **off by default** and require a separate affirmative in-app disclosure. Only accurate, recent, non-mock GPS fixes on a matched route are paired with recent serving-cell identities while tracking is visible. Neighbours are used for inference, not automatically treated as confirmed observation sources. No new background location permission is requested.

Reports queue privately on the phone for up to seven days, deduplicated by cell, approximately 100 m spatial bin and day; at most 500 remain queued. Uploads require an app session/online state. The private server has per-contributor quotas, geographic/type/accuracy checks, replay deduplication and no client read permission. Raw reports older than 30 days are removed by an hourly Supabase Cron job, independently of GitHub. A paused project cannot execute cleanup; monitor/resume it and run the prune function before re-enabling uploads. Users can disable uploads, clear the local queue and delete their private server observations. Anonymous authentication is not a promise of anonymity; operators still receive normal network information. Do not claim removing names makes precise location non-sensitive.

Only aggregates supported by **at least 3 contributors, 2 days and 5 reports** in a spatial bin enter releases. Public data contains no contributor IDs, exact observation times or individual journey traces. It describes where a cell was received, not where its antenna stands. GPS mock flags and thresholds reduce bad input; they cannot eliminate determined spoofing or all re-identification risks. Previously downloaded public aggregate releases cannot be recalled. Keep raw submissions and admin keys out of public Actions logs/artifacts.

## Bundled starter

After a **real, licensed, non-test** atlas is available, set `RAILCHART_STARTER_DB` to the generated gzip when building Android. Use `REQUIRE_TOWER_STARTER=1` for a distribution build that promises first-install offline cell coverage. Do not ship test fixtures or an empty database as coverage. The app independently rejects test-only/invalid starters. The user's saved timetable/route is still required for a chosen journey.

## Validation boundaries

Local builder/geometry tests, app inference/privacy tests and Android compilation can run without accounts. Supabase migrations/permissions and hosted release download must additionally be tested against the created project/repository. Physical GPS, SIM/dual-SIM/neighbour availability, actual Indian coverage and battery behaviour require phone testing. These cannot be established with synthetic fixtures.
