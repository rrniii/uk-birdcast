import json

import pytest

from birdcast_uk.mixture_archive import sha256, write
from birdcast_uk.mixture_publication import stage_details
from birdcast_uk.mixture_refresh import changed_files, seed_groups


def test_refresh_selects_only_changed_verified_wind_inputs(tmp_path):
    vpts = tmp_path / "biorad_vpts/current_ci_le4_range5_35km/single-site"
    wind = tmp_path / "era5_wind"
    source = vpts / "chenies/2026/20261124_sp_vpts.csv"
    source.parent.mkdir(parents=True)
    source.write_text("source")
    breeze = (
        wind
        / "matched/current_ci_le4_range5_35km/single-site/chenies/2026/20261124_sp_era5_wind.csv"
    )
    breeze.parent.mkdir(parents=True)
    breeze.write_text("wind")
    write(
        breeze.with_suffix(".provenance.json"),
        {"source_sha256": sha256(source), "csv_sha256": sha256(breeze)},
    )
    manifest = tmp_path / "wind.json"
    write(
        manifest,
        {
            "vpts_root": str(vpts),
            "wind_root": str(wind),
            "verify": [
                {"radar": "chenies", "start": "2026-11-24", "end": "2026-11-24", "files": 1}
            ],
        },
    )
    changed = changed_files(manifest, {})
    assert len(changed) == 1
    assert changed[0]["wind"] == str(breeze)
    live_shape = json.loads(manifest.read_text())
    live_shape["vpts_root"] = str(vpts.parent)
    write(manifest, live_shape)
    assert changed_files(manifest, {}) == changed
    from pathlib import Path

    output = Path(changed[0]["output"])
    output.parent.mkdir(parents=True)
    output.write_text("mixture")
    previous = {str(output): {**changed[0], "mixture_sha256": sha256(output)}}
    assert changed_files(manifest, previous) == []
    breeze.write_text("revised")
    with pytest.raises(ValueError, match="hashes changed"):
        changed_files(manifest, previous)
    write(
        breeze.with_suffix(".provenance.json"),
        {"source_sha256": sha256(source), "csv_sha256": sha256(breeze)},
    )
    assert len(changed_files(manifest, previous)) == 1


def test_only_unchanged_groups_are_reused(tmp_path):
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    groups = [
        {"radar": "chenies", "year": year, "files": [{"output_sha256": str(year)}]}
        for year in (2025, 2026)
    ]
    write(old, {"groups": groups})
    old_build = tmp_path / "old"
    for index in range(2):
        root = old_build / "groups" / f"{index:03d}"
        for name in ("hourly.jsonl", "daily.json", "receipts.json"):
            write(root / name, [])
        write(
            root / "result.json",
            {"manifest_sha256": sha256(old), "hourly_sha256": sha256(root / "hourly.jsonl")},
        )
    groups[1]["files"].append({"output_sha256": "new"})
    write(new, {"groups": groups})
    build = tmp_path / "new"
    assert seed_groups(old, old_build, new, build) == [1]
    result = json.loads((build / "groups/000/result.json").read_text())
    assert result["manifest_sha256"] == sha256(new)
    assert result["reused_from"] == str(old_build / "groups/000")


def test_identical_details_keep_their_published_immutable_path(tmp_path):
    detail = tmp_path / "detail.json"
    write(detail, {"rows": []})
    receipts = tmp_path / "receipts.json"
    write(
        receipts,
        [
            {
                "radar": "chenies",
                "date": "20261124",
                "pulse": "sp",
                "detail": str(detail),
                "detail_sha256": sha256(detail),
            }
        ],
    )
    from pathlib import Path

    identity = "details/chenies/2026/20261124_sp.json"
    old = "archive/historical-mixture/old/" + identity
    public = tmp_path / "public"
    indexes = stage_details(
        receipts,
        public / "archive/historical-mixture/new",
        Path("archive/historical-mixture/new"),
        reuse={identity: {"path": old, "sha256": sha256(detail)}},
        output_root=public,
    )
    index = json.loads((public / indexes["2026"]).read_text())
    assert index["files"] == [{"path": old, "sha256": sha256(detail)}]
    assert (public / old).read_bytes() == detail.read_bytes()
    assert not (public / "archive/historical-mixture/new" / identity).exists()
