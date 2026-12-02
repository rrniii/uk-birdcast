import math

import pytest

from birdcast_uk.mixture import coverage, normalize
from birdcast_uk.observed import _profiles_from_rows


def layer(**extra):
    return {
        "source_radar": "chenies",
        "source_datetime": "2016-05-04T00:00:10Z",
        "radar": "chenies",
        "datetime": "2016-05-04 00:00:10",
        "pulse": "sp",
        "height": "200",
        "radar_latitude": "51.69",
        "radar_longitude": "-0.53",
        "wind_status": "ok",
        "f": "0.5",
        "dens": "10",
        "eta": "110",
        "u": "3",
        "v": "4",
        "ff": "99",
        "dd": "180",
        "DBZH": "0",
        "gap": "FALSE",
        **extra,
    }


def test_corrected_vectors_replace_stale_derived_values():
    source = layer()
    result = normalize(source)
    assert result["ff"] == 5
    assert result["dd"] == pytest.approx(math.degrees(math.atan2(3, 4)))
    assert source["ff"] == "99"
    profile = _profiles_from_rows([source], altitude_min_m=200, altitude_max_m=4000)[0]
    assert profile["mtr_birds_km_h"] == pytest.approx(10 * 5 * 3.6 * 0.2)
    assert profile["sunrise_utc"] is not None


def test_density_fallback_does_not_restore_stale_speed():
    row = normalize(layer(f="", u="", v="", wind_status="missing"))
    assert row["dens"] == "10"
    assert row["ff"] is None and row["dd"] is None
    assert row["mixture_status"] == "retained_uncorrected"
    profile = _profiles_from_rows([row], altitude_min_m=200, altitude_max_m=4000)[0]
    assert profile["vid_birds_per_km2"] == 2
    assert profile["mtr_birds_km_h"] is None


def test_coverage_includes_valid_boundary_fractions_and_measured_zero():
    result = coverage(
        [
            layer(f="0"),
            layer(f="1", dens="0"),
            layer(f=""),
            layer(dens=""),
            layer(gap="TRUE"),
            layer(height="0"),
        ]
    )
    assert result == {
        "corrected": 2,
        "retained_uncorrected": 1,
        "missing": 1,
        "contributing_layers": 3,
        "correction_fraction": 2 / 3,
    }
    assert normalize({"ff": "99"}) == {"ff": "99"}


def test_impossible_fraction_is_rejected():
    with pytest.raises(ValueError):
        normalize(layer(f="1.5"))


def test_archive_worker_tracks_hashes_and_uses_corrected_speed(tmp_path):
    import csv
    import json

    from birdcast_uk.mixture_archive import process_file, sha256

    source = tmp_path / "source.csv"
    wind = tmp_path / "wind.csv"
    source.write_text("source\n")
    wind.write_text("wind\n")
    wind.with_suffix(".provenance.json").write_text(
        json.dumps({"source_sha256": sha256(source), "csv_sha256": sha256(wind)})
    )
    mixture = tmp_path / "20160504_sp_vpts.csv"
    row = layer()
    with mixture.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    record = {
        "source": str(source),
        "wind": str(wind),
        "output": str(mixture),
        "output_sha256": sha256(mixture),
        "rows": 1,
    }
    daily = {}
    receipt, hourly = process_file(record, "chenies", tmp_path / "details", daily)
    detail = json.loads(__import__("pathlib").Path(receipt["detail"]).read_text())
    assert detail["rows"][0]["ff"] == 5
    assert hourly[0]["mean_ground_speed_ms"] == 5
    assert hourly[0]["mixture_coverage"]["corrected"] == 1
    assert next(iter(daily.values()))["mixture_corrected"] == 1
    source.write_text("changed\n")
    with pytest.raises(ValueError, match="checksum changed"):
        process_file(record, "chenies", tmp_path / "details", {})
