# Mixture dataset implementation

The optional `mixture-default` dataset preserves the original dashboard default.
It consumes the separate 5–35 km bioRad mixture archive, with slow=1, fast=8,
drop_missing=false, keep_mixture=false. It is unrelated to the 50 km product.

## Scientific adapter

`birdcast_uk.mixture` derives speed and direction from output u/v. The installed
bioRad 0.12 implementation changes u/v but leaves the original ff/dd fields in
its exported table. Those stale fields must not enter traffic calculations.
The adapter preserves density fallback and makes missing vectors remain missing.
It supplies the DBZH/dbz_all alias for the existing solar metadata reader.
Coverage counts distinguish finite mixture fraction (including 0 and 1),
retained density without a finite fraction, and missing density, over non-gap
layers in the existing 200–4000 m interval. Coverage is not a calibration score.

## Implementation checkpoints

- Shared adapter, regression tests, source/wind/output hash checks and bounded
  radar-year archive workers implemented.
- Pending: archive canary and full derived-products run; public manifests and
  dataset selector; scientific model retraining and validation; recurring
  updates, deployment, public verification and a completed recurring cycle.

## Accepted model contract

Retrain the existing eight selected component forms on 2025-07-14–2026-07-13.
Keep the original radar and blocked-time folds and all-hour policy. Evaluate
later dates separately and compare on identical eligible radar/time keys.
A new `uk-gamm-mixture-default-v1` identity is a research preview: weak skill
must be reported, while numerical failures remain unavailable. ERA5 contributes
to both derived targets and predictors; validation against those targets is not
independent evidence of biological separation accuracy. Do not replace the
original frozen models or enable forecasting.
