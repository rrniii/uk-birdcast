"""Paired later-period diagnostics; these are not biological ground truth."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import subprocess
from pathlib import Path

from .joined import join_observed_to_era5
from .mixture import number
from .mixture_archive import sha256, write
from .mixture_models import LAST_DAY, TARGETS, relocate
from .observed import _hourly_rows, _profiles_from_rows
from .reanalysis import ERA5_FEATURES, OPTIONAL_ERA5_FEATURES, _normalise_row
from .selected_model import COMPONENT_MANIFEST_SHA256, validate_component_manifest


def prepare(inputs: Path, build: Path, weather: Path, output: Path) -> dict:
    frozen = json.loads(inputs.read_text())
    observations = {"original": [], "mixture": []}
    for index, group in enumerate(frozen["groups"]):
        if int(group["year"]) < int(LAST_DAY[:4]):
            continue
        folder = build / "groups" / f"{index:03d}"
        receipt = json.loads((folder / "result.json").read_text())
        hourly = folder / "hourly.jsonl"
        if (
            receipt["manifest_sha256"] != sha256(inputs)
            or sha256(hourly) != receipt["hourly_sha256"]
        ):
            raise ValueError("unverified mixture hourly input")
        observations["mixture"].extend(
            row
            for row in map(json.loads, hourly.read_text().splitlines())
            if row["time_utc"][:10] > LAST_DAY
        )
        for item in json.loads((folder / "receipts.json").read_text()):
            if item["date"] <= LAST_DAY.replace("-", ""):
                continue
            source = Path(item["source"])
            if sha256(source) != item["source_sha256"]:
                raise ValueError("later-period Original source changed")
            with source.open(newline="") as stream:
                rows = [{**row, "pulse": item["pulse"]} for row in csv.DictReader(stream)]
            profiles = _profiles_from_rows(rows, altitude_min_m=200, altitude_max_m=4000)
            observations["original"].extend(_hourly_rows(profiles, include_phenology=False))
    tables, diagnostics = {}, {}
    grid = {}
    for dataset, rows in observations.items():
        write(output / f"{dataset}-hourly.json", {"rows": rows})
        path = output / f"{dataset}-joined.json"
        diagnostics[dataset] = join_observed_to_era5(
            observed_hourly=output / f"{dataset}-hourly.json", era5_dir=weather, output=path
        )
        if diagnostics[dataset]["integrity_error_count"]:
            raise ValueError("conflicting later-period ERA5 features")
        normalized = []
        for row in json.loads(path.read_text())["rows"]:
            value = _normalise_row(row, 3)
            if value is None or not all(
                number(value.get(k)) is not None for k in (*ERA5_FEATURES, *OPTIONAL_ERA5_FEATURES)
            ):
                continue
            if value["time_utc"][:10] <= LAST_DAY:
                raise ValueError("training date leaked into later-period evaluation")
            coverage = row.get("observed_mixture_coverage", {})
            value["correction_fraction"] = coverage.get("correction_fraction")
            normalized.append(value)
            key = value["radar"], value["time_utc"]
            predictors = {
                k: value[k]
                for k in (
                    "radar",
                    "time_utc",
                    "longitude",
                    "latitude",
                    "easting_m",
                    "northing_m",
                    *ERA5_FEATURES,
                    *OPTIONAL_ERA5_FEATURES,
                )
            }
            if key in grid and grid[key] != predictors:
                raise ValueError("paired rows have different weather/spatial predictors")
            grid[key] = predictors
        tables[dataset] = normalized
    if not grid or not all(tables.values()):
        raise ValueError("no eligible later-period paired observations")
    keys = sorted(grid)
    grid_rows = [{**grid[key], "support": 1} for key in keys]
    with (output / "sites.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(grid_rows[0]))
        writer.writeheader()
        writer.writerows(grid_rows)
    write(output / "observations.json", tables)
    result = {
        "input_sha256": sha256(inputs),
        "sites_sha256": sha256(output / "sites.csv"),
        "observations_sha256": sha256(output / "observations.json"),
        "joins": diagnostics,
        "period": [min(k[1][:10] for k in keys), max(k[1][:10] for k in keys)],
        "independent_of_training_dates": True,
    }
    write(output / "prepared.json", result)
    return {
        "period": result["period"],
        "sites": len(keys),
        "rows": {key: len(value) for key, value in tables.items()},
    }


def score(observed: list[float], predicted: list[float]) -> dict:
    count = len(observed)
    if not count:
        return {"n": 0, "rmse": None, "mae": None, "bias": None, "r_squared": None}
    residual = [b - a for a, b in zip(observed, predicted)]
    mean = sum(observed) / count
    variance = sum((value - mean) ** 2 for value in observed)
    squared = sum(value * value for value in residual)
    return {
        "n": count,
        "rmse": math.sqrt(squared / count),
        "mae": sum(abs(v) for v in residual) / count,
        "bias": sum(residual) / count,
        "r_squared": 1 - squared / variance if variance else None,
    }


def report(output: Path) -> dict:
    prepared = json.loads((output / "prepared.json").read_text())
    if (
        sha256(output / "sites.csv") != prepared["sites_sha256"]
        or sha256(output / "observations.json") != prepared["observations_sha256"]
    ):
        raise ValueError("evaluation inputs changed")
    with (output / "sites.csv").open(newline="") as stream:
        sites = list(csv.DictReader(stream))
    predictions = {}
    for dataset in ("original", "mixture"):
        predictions[dataset] = {}
        for pulse in ("lp", "sp"):
            with (output / dataset / f"predictions_wide_{pulse}.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            if len(rows) != len(sites):
                raise ValueError("evaluation predictions do not align with sites")
            for site, row in zip(sites, rows):
                if row["time_utc"] != site["time_utc"] or any(
                    float(row[k]) != float(site[k]) for k in ("latitude", "longitude")
                ):
                    raise ValueError("evaluation prediction site/time mismatch")
                if any(number(row.get(k)) is None for k in TARGETS):
                    raise ValueError("non-finite later-period predictions")
                predictions[dataset][site["radar"], pulse, site["time_utc"]] = row
    observations = {
        name: {(row["radar"], row["pulse"], row["time_utc"]): row for row in rows}
        for name, rows in json.loads((output / "observations.json").read_text()).items()
    }
    common = set(observations["original"]) & set(observations["mixture"])
    metrics = []
    for pulse in ("lp", "sp"):
        for target in TARGETS:
            eligible = [
                key
                for key in sorted(common)
                if key[1] == pulse
                and all(
                    number(observations[name][key].get(target)) is not None for name in observations
                )
            ]
            for stratum in (
                "all",
                "corrected_at_least_90_percent",
                "partly_corrected",
                "retained_uncorrected",
            ):

                def included(key):
                    fraction = number(observations["mixture"][key].get("correction_fraction"))
                    return stratum == "all" or (
                        fraction is not None
                        and (
                            stratum == "corrected_at_least_90_percent"
                            and fraction >= 0.9
                            or stratum == "partly_corrected"
                            and 0 < fraction < 0.9
                            or stratum == "retained_uncorrected"
                            and fraction == 0
                        )
                    )

                keys = [key for key in eligible if included(key)]
                for target_dataset in observations:
                    values = [float(observations[target_dataset][key][target]) for key in keys]
                    for model in predictions:
                        estimates = [float(predictions[model][key][target]) for key in keys]
                        metrics.append(
                            {
                                "pulse": pulse,
                                "target": target,
                                "target_dataset": target_dataset,
                                "model_dataset": model,
                                "coverage_group": stratum,
                                **score(values, estimates),
                            }
                        )
    result = {
        "period": prepared["period"],
        "paired_radar_hours": len(common),
        "metrics": metrics,
        "interpretation": "Both models evaluated on the same eligible radar-hours, separately against Original and mixture-derived targets. Neither target is independent biological ground truth; ERA5 also contributes to mixture targets.",
        "inputs": prepared,
        "authorities": json.loads((output / "authorities.json").read_text()),
    }
    write(output / "evaluation.json", result)
    return result


def run(output: Path, original: Path, mixture: Path, project_root: Path, script: Path) -> dict:
    # Relocate paths in a private copy only; never replace the Original authority.
    validate_component_manifest(original)
    manifest = json.loads(original.read_text())
    for targets in manifest["components"].values():
        for component in targets.values():
            path = relocate(component["model_rds"], project_root)
            if sha256(path) != component["sha256"]:
                raise ValueError("Original evaluation component hash mismatch")
            component["model_rds"] = str(path)
    relocated = output / "original-relocated.json"
    write(relocated, manifest)
    authorities = {"original_source_sha256": COMPONENT_MANIFEST_SHA256}
    for name, path in (("original", relocated), ("mixture", mixture)):
        authorities[name] = sha256(path)
        subprocess.run(
            ["Rscript", str(script), str(path), str(output / "sites.csv"), str(output / name)],
            check=True,
            env={**os.environ, "BIRDCAST_UK_EXPECTED_COMPONENT_MANIFEST_SHA256": authorities[name]},
        )
    write(output / "authorities.json", authorities)
    result = report(output)
    return {"paired_radar_hours": result["paired_radar_hours"], "metrics": len(result["metrics"])}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run"))
    for name in ("inputs", "build", "weather", "original", "mixture", "project-root", "script"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = (
        prepare(args.inputs, args.build, args.weather, args.output)
        if args.action == "prepare"
        else run(args.output, args.original, args.mixture, args.project_root, args.script)
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
