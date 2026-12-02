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

- Implemented: scientific adapter; separate manifests and selector; normalized
  radar-detail profiles; bounded archive workers; eight fixed-form refits;
  held-out and paired later-period diagnostics; initial prediction arrays;
  guarded uploads; recurring observation and frozen-model updates.
- The archive canary passed on LOTUS. The full derived archive is processing.
  Runtime scientific validation, release review, production deployment, public
  verification, catch-up and the first recurring cycle remain acceptance gates.

## Operations

Private staging never updates public latest. `submit-mixture-training.py` runs
preparation, eight fits with at most two concurrent, and component assembly.
`submit-mixture-delivery.py` depends on verified archive/model jobs and stages
observations, 365 prediction days with at most four concurrent, later-period
evaluation, and model release assembly. All jobs write durable receipts.

The original model authority, original source VPTS, and 50 km products are
untouched. ERA5 wind remains under its own `era5_wind` root. Mixture source
products remain in `biorad_vpts/current_ci_le4_range5_35km_mixture/single-site`.
Dashboard state is separate under `birdcast/data/mixture-cycle`.

`mixture_publish` accepts only mixture publication plans. It uploads immutable
assets with four workers, GET/hash verifies new objects, then compares public
latest against its saved base before promotion. Identical detail files retain
their earlier immutable URL via the yearly detail index. A previous verified
publication receipt permits their reuse; changed data receive new URLs.

After both initial products are public and verified, initialize a private
state JSON containing `state=public_verified`, `inputs`, `build`,
`publication_plan`, and `models_verified=true`. The paths must identify the
verified observation build and its actual publication plan. Do not initialize
this from submission, job state or an unverified local build.

`submit-mixture-cycle.py` is intended for a separate daily 09:10 UTC entry.
It depends on the latest existing ERA5 wind verification job, refuses duplicate
active mixture cycles, and requires the verified initial state. Observations
rebuild only affected radar-years, archive replaced mixture files, reuse other
groups and preserve earlier public assets. Frozen-model updates reuse the exact
retained ERA5 grids behind Original daily publication; no duplicate CDS request
or model retraining is made. Missing retained weather grids cause a recorded
wait, not substituted data. A no-change observation run verifies public latest
and the newest detail files. Inspect completed jobs and public receipts before
reporting the first recurring run as verified.

Deployment still requires repository CI/review and an exact clean main commit.
Keep forecast services disabled. Never advertise a research-preview model as a
forecast or as an independent validation of biological separation.

## Accepted model contract

Retrain the existing eight selected component forms on 2025-07-14–2026-07-13.
Keep the original radar and blocked-time folds and all-hour policy. Evaluate
later dates separately and compare on identical eligible radar/time keys.
A new `uk-gamm-mixture-default-v1` identity is a research preview: weak skill
must be reported, while numerical failures remain unavailable. ERA5 contributes
to both derived targets and predictors; validation against those targets is not
independent evidence of biological separation accuracy. Do not replace the
original frozen models or enable forecasting.
