# Standard VPTS consumer deployment — 4 November 2026

The activated consumer commit is
`e6a9d3b3515349211e2af4f58cb684402883e929`, based on the existing live release
`e5213a27c5ab1d31878f4acc3249d465045dd6fd`. It is pushed on
`codex/vpts-standard-compat-live`. This record describes that deployment;
later documentation or formatting commits are not automatically active.

The earlier `c28b60e`-based implementation/worktree was superseded before
deployment because it predates live UI and operational changes. It must not
be used as a release source. This tracked record replaces the temporary
deployment plan kept in that earlier worktree.

## Activated routes

Cloud activation completed at **20:21:09 UTC** and JASMIN cron activation at
**20:20:35 UTC**. Both source and installed-package imports resolved to the
clean release. The cloud timer enabled/disabled states were preserved, and
the two JASMIN cron entries changed only their release/configuration paths.
No scientific product jobs, backfills, model changes or forecast enablement
were part of this cutover.

| Route | Activated location |
|---|---|
| Cloud source | `/opt/birdcast-uk/releases/vpts-standard-candidate-20261104` |
| Cloud runtime | That release's `.venv`, Python 3.10 and Astral 3.2 |
| Cloud route pointers | `/opt/birdcast-uk/repo` and `/opt/birdcast-uk/venv` |
| JASMIN source | `/gws/ssde/j25a/ncas_radar/vol2/birdcast/releases/vpts-standard-candidate-20261104` |
| JASMIN runtime | That release's `.venv`, using `jaspy/3.12/v20250704` with Astral 3.2 |
| JASMIN configuration | `historical-cycle.e6a9d3b.env` and `model-cycle.e6a9d3b.env` under the `birdcast` root |
| JASMIN cron cadence | Historical at minute 35; model at minute 20 |

Only `crow-radar-detail.js` changed in the existing web site and its staged
artifact copy. The activated public JavaScript SHA-256 was independently
verified as:

```text
791e994f9d333e326806a2383ee330e6759047830297b85218de4b51e888eb4e
```

The cloud candidate's virtual-environment launcher initially followed the
moving `/opt/birdcast-uk/venv` alias. It was corrected to the stable
`/usr/bin/python3.10` executable with `home = /usr/bin`; source and installed
package import checks then passed. Future virtual environments must use a
stable base interpreter rather than a release alias that will point back to
the environment being created.

## Validation

- The exact release passed 124 tests in the JASMIN scientific environment and
  94 observed/static/historical tests in the cloud's minimal environment.
  Browser behavior was also tested with Node. The immutable-release check
  passed on JASMIN.
- Static build and site installation passed in staging. The public asset
  hash and active runtime routes were checked after activation.
- Three actual vptstools-exported daily SP canaries each produced 144
  profiles, 24 hourly bins and complete solar metadata. Historical bioRad-day
  counts were 79 for Jersey 2020-04-08, 53 for Munduff 2022-11-04 and 41 for
  Munduff 2023-12-17. The latter had no valid MTR in its source sample.
- Schema compatibility checks over 131 existing daily files covered 27,187
  profiles and 62 complete nights. Classifications, rain QC, traffic and
  hourly inputs were unchanged; calculated solar events differed from
  suntools by less than one second. These checks do not claim equality to
  the old exporter's numeric rounding when native profiles are re-exported.

See [standard VPTS consumption](standard-vpts.md) for the data contract,
unresolved reason for sparse historical velocities and optional `vcp` warning.
The producer was activated separately at 20:22 UTC. Existing historical source
downloads were not bulk regenerated or republished by either deployment.

## Evidence retained

Cloud evidence is under:

```text
/opt/birdcast-uk/releases/vpts-standard-evidence-20261104
```

It includes the original source checksums, git status/diff/SHA, service/timer
states, complete site backup, staged artifacts, canary results and
`activation-receipt.json`, `activated-at-utc.txt`,
`activated-assets-sha256.txt`, and `unit-states-after.txt`.

JASMIN evidence is under:

```text
/gws/ssde/j25a/ncas_radar/vol2/birdcast/staging/vpts-standard-20261104
```

It includes `crontab-before.txt`, `crontab-candidate.txt`,
`crontab-immediate-before.txt`, `crontab-after.txt`, `crontab-verified.txt`
and `activated-at-utc.txt`. The active crontab exactly matched the prepared
candidate immediately after installation. No source-quality hold or weather
availability issue was bypassed by this compatibility release.

## Rollback

The old consumers cannot safely read canonical new-schema CSV. If rollback
becomes necessary after producer activation, first hold new-schema publication
and establish compatible source data, or retain the compatibility reader.

1. Recheck current routes, timer states, jobs and crontab. Preserve any changes
   made since this recorded cutover; the dated snapshots are not permission
   to overwrite unrelated subsequent work.
2. Pause only `birdcast-uk-static-site-refresh.timer` and
   `birdcast-uk-freshness.timer`, and let any running oneshot finish.
3. Atomically point cloud `repo` to
   `/opt/birdcast-uk/releases/e5213a27c5ab1d31878f4acc3249d465045dd6fd` and
   `venv` to that release's `.venv`. Restore only the changed web file from
   `site-before/crow-radar-detail.js` and its artifact copy from
   `artifact-crow-before.js` in the evidence directory.
4. Restore the timers to their recorded states. Verify imports and the
   original public JavaScript hash:
   `79b7579cb046a3a64a58ae16754d4d219bccd7cad6b70c20ff101c5f83b5423e`.
5. On JASMIN `cron`, revert only the two historical/model route entries to
   their previous release after checking for intervening schedule changes.
   Recheck the immutable-release gate and installed crontab.

No scientific data, analysis state, cursor or source archive is removed during
this rollback.
