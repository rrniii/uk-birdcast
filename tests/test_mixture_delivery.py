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
