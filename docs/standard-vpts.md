# Standard VPTS consumption

The compatibility release was deployed on cloud and JASMIN on 4 November 2026
at commit `e6a9d3b3515349211e2af4f58cb684402883e929`. See the
[deployment record and rollback guide](vpts-deployment-20261104.md) for the
verified runtime locations and evidence. Subsequent source cleanup commits
are not a new deployment unless a separate activation record says so.

The observed-product reader accepts the canonical `dbz_all` all-scatterer
reflectivity field emitted by Aloft vptstools and the legacy `DBZH` name. Rain
QC does not use `dbz`, which is biological reflectivity. The altitude interval,
rain thresholds, integration and all-hour model policy are unchanged.

The raw-profile browser component accepts both canonical ISO UTC timestamps
and the legacy space-separated timestamps. It uses the same all-scatterer
field aliases, preserves numeric zero, and treats blank cells as missing
instead of zero.

Standard VPTS CSV has no `day`, `sunrise` or `sunset` columns. For these files,
identified by the `dbz_all` field, the reader calculates missing solar times
from the UTC observation date and radar coordinates with Astral 3.2. The solar
centre elevation is -0.268 degrees, with no atmospheric refraction or radar
height correction. This matches the definition used by bioRad 0.12.0
`sunrise()`/`sunset()` via `suntools::crepuscule`; Astral's default sunrise
definition would be different. Existing explicit solar metadata and day flags
take precedence, including when only one solar time needs filling.

Missing or invalid coordinates in a standard file with missing solar times
raise an error with the radar and timestamp. Polar dates without a sunrise or
sunset also raise an error; they are outside the UK archive's coverage. Legacy
summary rows retain their existing behavior.

## What the historical import issue establishes

The affected files exposed a data-dependent import failure; a 2022 format
boundary has not been established. The old upstream daily exporter collapsed
distinct missing-value encodings to `NA`. With sparse velocity values, automatic
CSV type inference could then choose a logical column and reject valid numeric
measurements. The reason valid velocity estimates are sparse in those older
native profiles remains unresolved. Correct serialization prevents additional
loss during import and does not reconstruct absent measurements.

Avocet's replacement producer uses vptstools 0.4.0 for standard daily VPTS CSVs
and retains the existing HDF5 companions. This reader migration does not
regenerate or republish the historical source archive. No bulk historical
regeneration was part of the 4 November deployment.

Stock bioRad 0.12 can still emit a type warning for the official empty optional
`vcp` metadata field. That is a source CSV/stock bioRad inference limitation;
it is separate from this Python/browser consumer and from the resolved velocity
field failures. Do not invent VCP values or alter the standard schema to silence
it. Producer validation is recorded in the
[Avocet release report](https://github.com/rrniii/avocet-pipeline/blob/codex/vptstools-daily-export/docs/vptstools_release_20261104.md).

## Solar metadata validation

The calculation is not bit-identical to suntools. Validation on 131 existing
daily files from 17 UK radars found a maximum solar-time difference of 0.512
seconds. The regression fixture covers equinoxes and solstices for Munduff Hill
and Jersey, plus the following morning. It was generated on sci2 with bioRad
0.12.0 on 2026-11-04 using:

```r
bioRad::sunrise(as.POSIXct(date, tz = "UTC"), lat = latitude, lon = longitude)
bioRad::sunset(as.POSIXct(date, tz = "UTC"), lat = latitude, lon = longitude)
# Format as %Y-%m-%dT%H:%M:%OS6Z in UTC.
```

Tests require solar times within one second, identical five-minute day/night
classification and night dates, and stable integration and coverage (allowing
two seconds in the expected night length). An observation within one second
of a sunrise/sunset can differ in classification between the algorithms.
All-hour model aggregates are tested for exact equality.

A full read of those 131 existing files, with `DBZH` renamed to `dbz_all` and
the exporter-specific solar/height-reference columns removed, covered 27,187
profiles and 62 complete nights. Day/night classification, night dates, rain
QC, integrated traffic, quality classes and all-hour aggregates were identical.
At the existing whole-second output precision, expected night length changed
by at most one second and coverage fraction by at most 0.000032. This checks
schema compatibility; it does not assert that re-exporting from native VP
files preserves the old exporter's numeric rounding.

References: [bioRad solar functions](https://github.com/adokter/bioRad/blob/0.12.0/R/sunrise_sunset.R),
[bioRad data-frame export](https://github.com/adokter/bioRad/blob/0.12.0/R/as.data.frame.R),
[Astral API](https://astral.readthedocs.io/en/latest/package.html#astral.sun.time_at_elevation).

## Historical daily diagnostic

The live release also publishes `bio_day_profile_fraction` in historical daily
statistics. For standard rows lacking an explicit `day`, this diagnostic uses
the same solar calculation as the observed reader. The historical product's
separate day/civil-twilight/night classification and local-solar-day grouping
remain unchanged. Profiles without usable density retain their previous
missing-observation behavior.
