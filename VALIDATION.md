# Hosted collector validation — 10 December 2026

- Python unit suite: 23 passing tests covering the builder, manual collectors and hosted worker. Hosted tests exercise shared credit accounting, early 429/JSON quota errors, invalid-key failover, invalid-request stop, retry delays and parking, duplicate pages, paginated resume, completed-area reuse, secret/private-table rejection and checkpoint corruption without replacement of usable state.
- GitHub Actions workflow: checked with actionlint 1.7.12. Download verified against the publisher's release checksum file.
- Actual precomputed 10 km queue: 484,607 unique geographic rectangles, with 6,455 prioritised around 12629 Yesvantpur–Pune. It uses a 500 m planning safety buffer and 3.61 km² equal-area grid; the atlas uses the actual 10 km cutoff. These counts differ from earlier approximate planning figures because the grid is slightly smaller and includes a sampling safety margin.
- Real public bootstrap: restores through checksum, compressed-size, decompression-size, schema, table allowlist and SQLite integrity checks. It retains 1,596 previously downloaded canonical cell records and the previous 678 request-credit timestamps. The real OpenCellID token was checked for absence from the prepared checkpoint, including its uncompressed SQLite bytes.
- Actual hosted-style atlas build using the supplied national geometry and those real records: 1,596 cells, 0 crowd aggregates, 10 km cutoff, compressed size 3,127,657 bytes. Observation age remains unknown (`sourceLastSeen=0`); no simulated records are included.
- No new OpenCellID calls, local scheduled task or background collector was started to prepare this change.

Those preparation checks did not verify hosted permissions, credentials or network access. The following activation checks now cover those parts. Real SIM/route coverage remains a phone field test.

## Hosted activation — 11 December 2026, IST

- Source uploaded to the separate public `hasheerahmed/railchart-tower-data` repository on default branch `main`. Local `.env`, `access token.txt` and private folders remain excluded. The existing local OpenCellID key was encrypted with the repository public key and stored using GitHub Actions Secrets.
- The first attempted hosted run exposed a test depending on an ambient credential. The test was made independent of that environment, and the test step now receives blank credential variables. No collection happened in the failed test run; GitHub masked the secret in its assertion output.
- [Initialisation run](https://github.com/hasheerahmed/railchart-tower-data/actions/runs/48621604907): all 23 tests passed, bootstrap restored, 80 credits durably reserved, collection and checkpoints succeeded, a validated atlas published and a daily progress commit written. Raw unique cells increased from 1,596 to 5,357; 5,187 passed the actual 10 km build cutoff. The published archive was downloaded locally and passed its SHA-256, compressed/uncompressed size, schema and SQLite integrity checks.
- [Normal resume run](https://github.com/hasheerahmed/railchart-tower-data/actions/runs/48622191466): restored the prior remote checkpoint without initialisation, retained quota history and continued collection. It completed 16 areas cumulatively, retained 9,168 unique raw cell records and published 8,914 records within 10 km. The stored rolling credit count was 838, including the earlier 678 local requests and two 80-credit cloud batches.
- Hourly schedule is active. Current allowance remains a shared 1,000 credits; the 20-account pool has not been enabled. GitHub can still delay/disable scheduled workflows, so Actions and collector status remain the operational evidence.
- Android 0.9.2 source is configured for this public feed. API keys and raw phone observations are not part of the app configuration. App unit checks pass; physical SIM matching and device download/battery behaviour still require phone testing.

## Daily request audit and separate-account upgrade — 11 December 2026

- 41 local tests pass, including twenty separate 1,000-credit ceilings, shared legacy-key budgets, early per-owner quota refusal without same-owner key rotation, pacing/fairness, HTTP-200 application errors, HTTP-403 access restrictions, IST midnight exports, retry chains, interrupted outcomes, daily upload failures and verified archive retention.
- The live version-1 checkpoint was downloaded and upgraded locally to collector schema 2. All 9,168 cells, 484,607 jobs and 838 prior credits were retained; no old request audits were fabricated. The migrated state passed allowlist, integrity and secret checks and a schema-2 pack/restore roundtrip.
- The app database remains schema 1; collector schema changes do not change the app download format. The user confirmed the twenty tokens are from twenty different accounts. The local ignored token-list file currently contains only eight, so the remaining values must be supplied through the new GitHub multiline secret before a twenty-account run can be verified.
- No actual 20-account run is claimed by local fixture tests. Hosted audit publication is verified separately after deployment.
