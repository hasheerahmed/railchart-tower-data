# Public, licensed bootstrap only

The compressed railway files are supplied Railnet/OpenStreetMap-derived geometry (© OpenStreetMap contributors, ODbL 1.0). The 12629 YPR–Pune path was assembled from the supplied railway route API and verified via its ordered stations. Keep the original attribution and database licence: https://www.openstreetmap.org/copyright .

`collector.state.gz` is a consistent compressed SQLite snapshot containing only canonical OpenCellID API cell records (OpenCellID contributors, CC BY-SA 4.0), precomputed public search rectangles, progress and request-credit accounting. Changes: India filtering, additional rounding uncertainty, identity deduplication and railway search planning. It contains **no API key, phone/user identifiers or raw contributed location observations**. See `state.json` for its size/hash and `summary.json` for initial counts. Preserve https://creativecommons.org/licenses/by-sa/4.0/ when redistributing the cell data.

The seed is partial, not a national coverage claim. Observation dates absent from the provider response remain unknown. Download/build time is not observation time. The hourly workflow resumes from remote checkpoints after its first initialisation; it never repeatedly falls back to this seed on download failure.
