from birdcast_uk.mixture_models import replace_targets


def test_training_uses_corrected_targets_without_changing_weather():
    original = {
        "mtr_birds_km_h": 99,
        "vid_birds_per_km2": 99,
        "bird_u_ms": 99,
        "bird_v_ms": 99,
        "u_850_ms": -3,
    }
    hourly = {
        "usable_mtr_profile_count": 6,
        "rain_suspect_fraction": 0,
        "mean_mtr_birds_km_h": 0,
        "mean_vid_birds_per_km2": 0,
        "mean_ground_speed_ms": 5,
        "dominant_direction_deg": 90,
        "mixture_coverage": {
            "corrected": 10,
            "retained_uncorrected": 2,
            "missing": 1,
            "correction_fraction": 10 / 12,
        },
    }
    result = replace_targets(original, hourly)
    assert result["mtr_birds_km_h"] == 0
    assert result["bird_u_ms"] == 5
    assert result["u_850_ms"] == -3
    assert result["original_bird_u_ms"] == 99
    assert result["mixture_retained_uncorrected"] == 2
    assert replace_targets(original, {**hourly, "usable_mtr_profile_count": 2}) is None
    assert replace_targets(original, {**hourly, "rain_suspect_fraction": 0.6}) is None


def test_prepare_freezes_original_calendar_cutoff_and_model_forms(tmp_path):
    import csv
    import json
    from pathlib import Path

    from birdcast_uk.mixture_archive import sha256, write
    from birdcast_uk.mixture_models import prepare

    project = tmp_path / "project"
    table = project / "training.csv"
    project.mkdir()
    original = []
    for pulse in ("lp", "sp"):
        for radar in ("a", "b"):
            for stamp in ("2025-07-14T00:00:00Z", "2026-07-13T23:00:00Z"):
                original.append(
                    dict(
                        radar=radar,
                        pulse=pulse,
                        time_utc=stamp,
                        easting_m=1,
                        mtr_birds_km_h=99,
                        vid_birds_per_km2=99,
                        bird_u_ms=99,
                        bird_v_ms=99,
                    )
                )
    with table.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(original[0]))
        writer.writeheader()
        writer.writerows(original)
    spec = dict(
        training_csv=str(table),
        predictors=["easting_m"],
        gamm_options={},
        validation={},
        intensity_targets=["mtr_birds_km_h", "vid_birds_per_km2"],
        vector_targets=["bird_u_ms", "bird_v_ms"],
    )
    for relative in (
        "artifacts/gamm-experiments/selected_uk_holdout_v2/spec.json",
        "artifacts/gamm-experiments/vertical_wind_layers_full/vertical_wind_925_interaction/spec.json",
    ):
        write(project / relative, spec)
    inputs = tmp_path / "inputs.json"
    write(inputs, {"groups": [{"year": 2025}, {"year": 2026}]})
    build = tmp_path / "build"
    for index, year in enumerate((2025, 2026)):
        directory = build / "groups" / f"{index:03d}"
        directory.mkdir(parents=True)
        hourly = directory / "hourly.jsonl"
        with hourly.open("w") as stream:
            for row in original:
                if row["time_utc"].startswith(str(year)):
                    stream.write(
                        json.dumps(
                            {
                                **row,
                                "usable_mtr_profile_count": 6,
                                "rain_suspect_fraction": 0,
                                "mean_mtr_birds_km_h": 10,
                                "mean_vid_birds_per_km2": 2,
                                "mean_ground_speed_ms": 5,
                                "dominant_direction_deg": 90,
                                "mixture_coverage": {"correction_fraction": 0.5},
                            }
                        )
                        + "\n"
                    )
        write(
            directory / "result.json",
            {"manifest_sha256": sha256(inputs), "hourly_sha256": sha256(hourly)},
        )
    plan = prepare(inputs, build, project, tmp_path / "training")
    assert len(plan["components"]) == 8
    for component in plan["components"]:
        result = json.loads(Path(component["spec"]).read_text())
        assert result["validation"]["cutoff_time_utc"] == "2025-07-14T00:00:00Z"
        assert result["gamm_options"]["targets"] == [component["target"]]
        assert result["pulses"] == [component["pulse"]]
        assert result["validation"]["radars"] == ["a", "b"]
