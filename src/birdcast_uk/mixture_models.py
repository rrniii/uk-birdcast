"""Prepare fixed-form mixture GAMMs without changing the Original authority."""

from __future__ import annotations

import argparse
import copy
import csv
import json
import math
from pathlib import Path

from .mixture import ADAPTER_VERSION, DATASET_ID, DEFAULTS, number
from .mixture_archive import sha256, write

SELECTION_ID = "uk-gamm-mixture-default-v1"
FIRST_DAY = "2025-07-14"
LAST_DAY = "2026-07-13"
TARGETS = ("mtr_birds_km_h", "vid_birds_per_km2", "bird_u_ms", "bird_v_ms")


def public_provenance(path: Path) -> dict:
    manifest = json.loads(path.read_text())
    if (
        manifest.get("selection_id") != SELECTION_ID
        or manifest.get("dataset_id") != DATASET_ID
        or manifest.get("research_preview") is not True
        or manifest.get("evidence_window") != [FIRST_DAY, LAST_DAY]
    ):
        raise ValueError("invalid mixture component authority")
    components = manifest.get("components", {})
    if set(components) != {"lp", "sp"} or any(
        set(value) != set(TARGETS) for value in components.values()
    ):
        raise ValueError("incomplete mixture component authority")
    public = {"component_manifest_sha256": sha256(path), "components": {}}
    for pulse, targets in components.items():
        public["components"][pulse] = {}
        for target, component in targets.items():
            model = Path(component["model_rds"])
            if not model.is_absolute():
                model = path.parent / model
            if sha256(model) != component["sha256"]:
                raise ValueError(f"mixture component changed: {pulse}/{target}")
            public["components"][pulse][target] = {
                key: value for key, value in component.items() if key != "model_rds"
            }
    return public


def row_key(row: dict) -> tuple:
    return tuple(row[key] for key in ("radar", "pulse", "time_utc"))


def replace_targets(original: dict, hourly: dict) -> dict | None:
    """Use the existing all-hour quality contract and retain predictor values."""
    usable = number(hourly.get("usable_mtr_profile_count"))
    rain = number(hourly.get("rain_suspect_fraction"))
    mtr, vid = (
        number(hourly.get(key)) for key in ("mean_mtr_birds_km_h", "mean_vid_birds_per_km2")
    )
    if usable is None or usable < 3 or rain is None or rain > 0.5 or mtr is None or vid is None:
        return None
    row = dict(original)
    for target in TARGETS:
        row["original_" + target] = original.get(target, "")
    row.update(
        mtr_birds_km_h=mtr,
        vid_birds_per_km2=vid,
        profile_count=usable,
        rain_suspect_fraction=rain,
        bird_u_ms="",
        bird_v_ms="",
    )
    speed, direction = (
        number(hourly.get(key)) for key in ("mean_ground_speed_ms", "dominant_direction_deg")
    )
    if speed is not None and direction is not None:
        row["bird_u_ms"] = speed * math.sin(math.radians(direction))
        row["bird_v_ms"] = speed * math.cos(math.radians(direction))
    for key, value in hourly["mixture_coverage"].items():
        row["mixture_" + key] = value if value is not None else ""
    return row


def relocate(path: str, project_root: Path) -> Path:
    old = "/gws/ssde/j25a/ncas_radar/vol2/avocet/birdcast-uk/"
    return project_root / path[len(old) :] if path.startswith(old) else Path(path)


def prepare(inputs: Path, build: Path, project_root: Path, output: Path) -> dict:
    if (output / "training-plan.json").exists():
        raise FileExistsError(output / "training-plan.json")
    frozen = json.loads(inputs.read_text())
    observed = {}
    group_hashes = {}
    for index, group in enumerate(frozen["groups"]):
        if int(group["year"]) not in {2025, 2026}:
            continue
        directory = build / "groups" / f"{index:03d}"
        receipt = json.loads((directory / "result.json").read_text())
        path = directory / "hourly.jsonl"
        if receipt["manifest_sha256"] != sha256(inputs) or sha256(path) != receipt["hourly_sha256"]:
            raise ValueError(f"stale/unverified training observations: {path}")
        group_hashes[str(index)] = receipt["hourly_sha256"]
        with path.open() as stream:
            for line in stream:
                row = json.loads(line)
                if FIRST_DAY <= row["time_utc"][:10] <= LAST_DAY:
                    key = row_key(row)
                    if key in observed:
                        raise ValueError(f"duplicate observation hour: {key}")
                    observed[key] = row
    spec_paths = {
        "baseline": project_root / "artifacts/gamm-experiments/selected_uk_holdout_v2/spec.json",
        "sp_vectors": project_root
        / "artifacts/gamm-experiments/vertical_wind_layers_full/vertical_wind_925_interaction/spec.json",
    }
    entries = []
    for pulse in ("lp", "sp"):
        for target in TARGETS:
            name = "sp_vectors" if pulse == "sp" and target.startswith("bird_") else "baseline"
            spec = json.loads(spec_paths[name].read_text())
            source_table = relocate(spec["training_csv"], project_root)
            with source_table.open(newline="") as stream:
                original = [row for row in csv.DictReader(stream) if row["pulse"] == pulse]
            if (
                min(row["time_utc"][:10] for row in original) != FIRST_DAY
                or max(row["time_utc"][:10] for row in original) != LAST_DAY
            ):
                raise ValueError("Original training window differs from established year")
            complete = [
                row
                for row in original
                if all(number(row.get(k)) is not None for k in [target, *spec["predictors"]])
            ]
            times = sorted({row["time_utc"] for row in complete})
            cutoff = times[max(1, math.floor(len(times) * 0.8)) - 1]
            radars = sorted({row["radar"] for row in complete})
            rows = [
                replace_targets(row, observed[row_key(row)])
                for row in original
                if row_key(row) in observed
            ]
            rows = [
                row
                for row in rows
                if row is not None
                and all(number(row.get(k)) is not None for k in [target, *spec["predictors"]])
            ]
            if sorted({row["radar"] for row in rows}) != radars:
                raise ValueError(f"mixture training loses a validation radar: {pulse}/{target}")
            component = output / f"{pulse}-{target}"
            component.mkdir(parents=True, exist_ok=True)
            training_csv = component / "training.csv"
            keys = list(dict.fromkeys(key for row in rows for key in row))
            with training_csv.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=keys)
                writer.writeheader()
                writer.writerows(rows)
            spec = copy.deepcopy(spec)
            spec.update(
                selection_id=SELECTION_ID,
                dataset_id=DATASET_ID,
                training_csv=str(training_csv),
                pulses=[pulse],
            )
            spec["gamm_options"]["targets"] = [target]
            spec["validation"].update(
                cutoff_time_utc=cutoff, radars=radars, write_prediction_rows=True
            )
            spec["mixture_contract"] = {
                "adapter_version": ADAPTER_VERSION,
                "bioRad_defaults": DEFAULTS,
                "first_day": FIRST_DAY,
                "last_day": LAST_DAY,
                "research_preview": True,
                "source_training_sha256": sha256(source_table),
                "source_spec_sha256": sha256(spec_paths[name]),
                "training_sha256": sha256(training_csv),
                "input_manifest_sha256": sha256(inputs),
            }
            spec_path = component / "spec.json"
            write(spec_path, spec)
            entries.append(
                {
                    "pulse": pulse,
                    "target": target,
                    "spec": str(spec_path),
                    "output": str(component / "result"),
                    "rows": len(rows),
                    "original_rows": len(original),
                    "cutoff_time_utc": cutoff,
                    "spec_sha256": sha256(spec_path),
                }
            )
    plan = {
        "selection_id": SELECTION_ID,
        "dataset_id": DATASET_ID,
        "evidence_window": [FIRST_DAY, LAST_DAY],
        "groups": group_hashes,
        "components": entries,
    }
    write(output / "training-plan.json", plan)
    return plan


def assemble(plan_path: Path, output: Path) -> dict:
    plan = json.loads(plan_path.read_text())
    components = {"lp": {}, "sp": {}}
    diagnostics = []
    coverage_metrics = []
    for entry in plan["components"]:
        directory = Path(entry["output"])
        pulse, target = entry["pulse"], entry["target"]
        if sha256(Path(entry["spec"])) != entry["spec_sha256"]:
            raise ValueError("training specification changed")
        path = directory / f"gamm_{pulse}_{target}.rds"
        metrics = json.loads((directory / "metrics.json").read_text())
        selected = [
            row for row in metrics["metrics"] if row["pulse"] == pulse and row["target"] == target
        ]
        if {row["validation"] for row in selected} != {"leave_one_radar_out", "blocked_time"}:
            raise ValueError(f"missing held-out validation for {pulse}/{target}")
        if any(
            number(row.get(key)) is None
            for row in selected
            for key in ("rmse", "mae", "bias", "r_squared")
        ):
            raise ValueError(f"invalid validation metrics for {pulse}/{target}")
        components[pulse][target] = {
            "model_rds": str(path),
            "sha256": sha256(path),
            "prediction_transform": "square_nonnegative"
            if target == "mtr_birds_km_h"
            else "cube_nonnegative"
            if target == "vid_birds_per_km2"
            else "identity",
            "uncertainty_scale": "model_linear_predictor_standard_error",
            "validation": selected,
            "training_sha256": json.loads(Path(entry["spec"]).read_text())["mixture_contract"][
                "training_sha256"
            ],
        }
        diagnostics.extend(selected)
        from .mixture_evaluation import score

        with (directory / f"validation_{pulse}_{target}.csv").open(newline="") as stream:
            predictions = list(csv.DictReader(stream))
        for validation in ("leave_one_radar_out", "blocked_time"):
            for group, lower, upper in (
                ("retained_uncorrected", 0, 0),
                ("partly_corrected", 0, 0.9),
                ("corrected_at_least_90_percent", 0.9, 1),
            ):
                selected_rows = [
                    row
                    for row in predictions
                    if row["validation"] == validation
                    and (value := number(row["correction_fraction"])) is not None
                    and (
                        value == 0
                        if group == "retained_uncorrected"
                        else lower < value < upper
                        if group == "partly_corrected"
                        else lower <= value <= upper
                    )
                ]
                coverage_metrics.append(
                    {
                        "pulse": pulse,
                        "target": target,
                        "validation": validation,
                        "coverage_group": group,
                        **score(
                            [float(row["observed"]) for row in selected_rows],
                            [float(row["predicted"]) for row in selected_rows],
                        ),
                    }
                )
    manifest = {
        "schema_version": "uk-gamm-component-selection-v1",
        "selection_id": SELECTION_ID,
        "dataset_id": DATASET_ID,
        "research_preview": True,
        "components": components,
        "evidence_window": [FIRST_DAY, LAST_DAY],
        "training_plan_sha256": sha256(plan_path),
        "limitations": [
            "Experimental mixture-based reanalysis; predictive skill varies by pulse and target.",
            "ERA5 wind contributes to both targets and predictors; agreement does not independently validate biological separation.",
            "Density retained without correction follows the archived bioRad defaults.",
        ],
    }
    write(output, manifest)
    write(
        output.with_name("validation.json"),
        {
            "selection_id": SELECTION_ID,
            "metrics": diagnostics,
            "coverage_metrics": coverage_metrics,
        },
    )
    return {"manifest": str(output), "sha256": sha256(output), "components": 8}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "assemble"))
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--build", type=Path)
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = (
        prepare(args.inputs, args.build, args.project_root, args.output)
        if args.action == "prepare"
        else assemble(args.plan, args.output)
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
