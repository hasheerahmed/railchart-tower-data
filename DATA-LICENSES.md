# Dataset provenance

OpenCellID data, when a licensed input is available, is credited to OpenCellID contributors under CC BY-SA 4.0: https://opencellid.org/ and https://creativecommons.org/licenses/by-sa/4.0/ . Preserve attribution, describe filtering/snapping changes and retain the source's licence for derived cell data.

Railway geometry from the supplied Railnet route endpoint identifies OpenStreetMap contributors and ODbL 1.0. Preserve that attribution and the applicable database obligations: https://www.openstreetmap.org/copyright . Geometry is used to calculate candidate track positions, never to establish that a phone is aboard a train.

Opt-in crowd releases contain only thresholded coverage aggregates, not raw phone observations, device/account identifiers or exact travel timestamps. These are **observed reception locations**, not surveyed antenna positions. Treat their published derived coverage as CC BY-SA 4.0, with any applicable geometry attribution retained.

Do not automatically download/repackage a mirror with an unknown licence. In particular, the April 2023 Kaggle India mirror was found with licence metadata `Unknown`; it is not configured or bundled here. India MCC 404/405 exports are currently not available from OpenCellID's download listing. Do not label a rebuild of old input data as new measurements.
