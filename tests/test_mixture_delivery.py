import json
from datetime import date

import pytest
from test_model_cycle import POINTS, predictions
from test_publication import _write_selected_model_release

from birdcast_uk import mixture_publish
from birdcast_uk.mixture_archive import write
from birdcast_uk.mixture_evaluation import score
from birdcast_uk.mixture_models import FIRST_DAY, LAST_DAY, SELECTION_ID
from birdcast_uk.model_cycle import stage_extension
from birdcast_uk.publication import build_model_extension_plan, validate_publication_plan
from birdcast_uk.reanalysis import _stream_wide_daily_assets


def test_mixture_extension_preserves_its_own_authority(tmp_path):
    baseline = _write_selected_model_release(tmp_path / "baseline")
    previous = json.loads((baseline / "latest/gam-era5.json").read_text())
    previous = json.loads(
        json.dumps(previous).replace(
            "archive/reanalysis/gam-era5/", "archive/reanalysis/gam-era5-mixture/"
        )
    )
    previous.update(
        dataset_id="mixture-default",
        selection_id=SELECTION_ID,
        research_preview=True,
        release_status="research-preview",
        evidence_window=[FIRST_DAY, LAST_DAY],
    )
    source = predictions(tmp_path / "predictions")
    _, grid, _, _, _ = _stream_wide_daily_assets(
        source / "predictions_wide_lp.csv", tmp_path / "sample", pulse="lp", model_family="gamm"
    )
    previous["grid"] = grid
    root = tmp_path / "extension"
    current = stage_extension(
        previous=previous,
        day=date(2026, 7, 14),
        predictions=source,
        output_root=root,
        coordinates=POINTS,
        provenance={},
        product="gam-era5-mixture",
    )
    plan = build_model_extension_plan(root, root / "plan.json", product="gam-era5-mixture")
    assert validate_publication_plan(root / "plan.json") == plan
    assert len(plan["objects"]) == 4
    assert all(
        "gam-era5-mixture/" in obj["key"] or obj["key"].endswith("gam-era5-mixture.json")
        for obj in plan["objects"]
    )
    current["rolling_update"]["evidence_window"][1] = "2026-07-14"
    write(root / "latest/gam-era5-mixture.json", current)
    with pytest.raises(ValueError, match="rolling provenance"):
        build_model_extension_plan(root, root / "plan.json", product="gam-era5-mixture")


def test_failed_public_asset_verification_never_promotes(tmp_path, monkeypatch):
    source = tmp_path / "asset.json"
    source.write_text("{}")
    plan_path = tmp_path / "plan.json"
    plan_path.write_text("{}")
    from birdcast_uk.mixture_archive import sha256

    asset = {
        "key": "birdcast-uk/archive/x.json",
        "source": str(source),
        "size": 2,
        "sha256": sha256(source),
        "content_type": "application/json",
    }
    latest = {**asset, "key": "birdcast-uk/latest/historical-mixture.json"}
    plan = {
        "products": ["historical-mixture"],
        "object_prefix": "birdcast-uk",
        "objects": [asset, latest],
    }
    monkeypatch.setattr(mixture_publish, "validate_publication_plan", lambda _: plan)
    monkeypatch.setattr(mixture_publish, "read_pointer", lambda _: None)
    monkeypatch.setattr(
        mixture_publish, "fetch_public", lambda _: {"mode": "disabled", "data_available": False}
    )

    def corrupt(*args):
        raise ValueError("public bytes differ")

    monkeypatch.setattr(mixture_publish, "verify_object", corrupt)
    calls = []
    monkeypatch.setattr(
        mixture_publish.subprocess, "run", lambda *args, **kwargs: calls.append(args)
    )
    with pytest.raises(ValueError, match="public bytes differ"):
        mixture_publish.publish(
            plan_path, config=tmp_path / "config", base="https://example.test", bucket="test"
        )
    assert calls == []
    assert not plan_path.with_suffix(".published.json").exists()


def test_later_period_scores_preserve_negative_skill_and_missing_strata():
    assert score([], []) == {"n": 0, "rmse": None, "mae": None, "bias": None, "r_squared": None}
    result = score([0, 2], [5, 5])
    assert result["r_squared"] < 0
    assert result["bias"] == 4
    assert score([0, 0], [0, 0])["r_squared"] is None


def test_public_evaluation_keeps_evidence_without_private_paths():
    from birdcast_uk.mixture_delivery import public_evaluation

    evidence = {
        "period": ["2026-07-14", "2026-10-29"],
        "paired_radar_hours": 12,
        "metrics": [],
        "interpretation": "Derived targets",
        "authorities": {},
        "inputs": {
            "input_sha256": "a",
            "sites_sha256": "b",
            "observations_sha256": "c",
            "independent_of_training_dates": True,
            "joins": {
                "mixture": {
                    "row_count": 12,
                    "observed_source": "/private/observations",
                    "era5_source_files": ["/private/weather"],
                }
            },
        },
    }
    result = public_evaluation(evidence)
    assert result["inputs"]["joins"]["mixture"] == {"row_count": 12}
    assert "/private/" not in json.dumps(result)
    evidence["period"][0] = "2026-07-13"
    with pytest.raises(ValueError, match="overlaps training"):
        public_evaluation(evidence)


def test_later_period_comparison_uses_identical_keys_and_separate_targets(tmp_path):
    import csv

    from birdcast_uk.mixture_archive import sha256
    from birdcast_uk.mixture_evaluation import report
    from birdcast_uk.mixture_models import TARGETS

    sites = [
        {"radar": radar, "time_utc": "2026-07-14T00:00:00Z", "latitude": 52, "longitude": -1}
        for radar in ("one", "two", "unpaired")
    ]
    with (tmp_path / "sites.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(sites[0]))
        writer.writeheader()
        writer.writerows(sites)
    tables = {
        name: [
            {
                **site,
                "pulse": "sp",
                "correction_fraction": 1 if site["radar"] == "one" else 0,
                **dict.fromkeys(TARGETS, value),
            }
            for site in sites[:count]
        ]
        for name, value, count in (("original", 10, 3), ("mixture", 5, 2))
    }
    write(tmp_path / "observations.json", tables)
    write(
        tmp_path / "prepared.json",
        {
            "sites_sha256": sha256(tmp_path / "sites.csv"),
            "observations_sha256": sha256(tmp_path / "observations.json"),
            "period": ["2026-07-14", "2026-07-14"],
        },
    )
    write(tmp_path / "authorities.json", {})
    for dataset, estimate in (("original", 10), ("mixture", 5)):
        (tmp_path / dataset).mkdir()
        for pulse in ("lp", "sp"):
            with (tmp_path / dataset / f"predictions_wide_{pulse}.csv").open(
                "w", newline=""
            ) as stream:
                rows = [{**site, **dict.fromkeys(TARGETS, estimate)} for site in sites]
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
    result = report(tmp_path)
    assert result["paired_radar_hours"] == 2
    values = [
        row
        for row in result["metrics"]
        if row["pulse"] == "sp" and row["target"] == TARGETS[0] and row["coverage_group"] == "all"
    ]
    assert all(row["n"] == 2 for row in values)
    assert all(
        row["rmse"] == (0 if row["target_dataset"] == row["model_dataset"] else 5) for row in values
    )
    assert {
        row["n"]
        for row in result["metrics"]
        if row["pulse"] == "sp" and row["coverage_group"] == "retained_uncorrected"
    } == {1}


def test_rolling_model_reuses_only_the_published_grid_hash(tmp_path, monkeypatch):
    from birdcast_uk import mixture_model_cycle as cycle
    from birdcast_uk.mixture_archive import sha256

    grid = tmp_path / "runs/20260714-valid/grid.csv"
    grid.parent.mkdir(parents=True)
    grid.write_text("verified weather")
    original = {
        "assets": {
            "sp": {"2026-07-14": "archive/reanalysis/gam-era5/updates/one/daily/sp/20260714.json"}
        }
    }
    monkeypatch.setattr(cycle, "fetch_public", lambda _: {"grid_sha256": sha256(grid)})
    checks = []
    monkeypatch.setattr(cycle, "validate_grid_day", lambda *args: checks.append(args))
    assert (
        cycle.find_verified_grid(
            tmp_path, original, date(2026, 7, 14), "https://example.test", POINTS
        )
        == grid
    )
    assert len(checks) == 1
    monkeypatch.setattr(cycle, "fetch_public", lambda _: {"grid_sha256": "0" * 64})
    assert (
        cycle.find_verified_grid(
            tmp_path, original, date(2026, 7, 14), "https://example.test", POINTS
        )
        is None
    )
