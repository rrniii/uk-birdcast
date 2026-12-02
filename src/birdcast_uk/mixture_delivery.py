"""Stage mixture products against frozen public comparison and model authorities."""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
from datetime import date
from pathlib import Path

from .config import DEFAULT_PUBLIC_BASE_URL, OBJECT_PREFIX
from .historical import build_historical_products
from .mixture import DATASET_ID
from .mixture_archive import assemble, sha256, write
from .mixture_models import LAST_DAY, public_provenance
from .model_cycle import fetch_public, frame_coordinates, validate_grid_day
from .publication import build_publication_plan
from .reanalysis import _stream_wide_daily_assets, publish_wide_reanalysis
from .selected_model import qualified_dates, validate_grid_archive


def context(output: Path, base: str) -> dict:
    """Freeze comparison scales and boundary once; retain its retrieval evidence."""
    path = output / "comparison-context.json"
    if path.exists():
        return json.loads(path.read_text())
    manifests = {
        p: fetch_public(f"{base}/latest/{p}.json") for p in ("historical", "gam-era5", "forecast")
    }
    forecast = manifests["forecast"]
    if forecast.get("mode") != "disabled" or forecast.get("data_available") is not False:
        raise ValueError("forecast must remain disabled")
    model = manifests["gam-era5"]
    first = qualified_dates()[0]
    frame = fetch_public(f"{base}/{model['assets']['sp'][first]}")
    points = frame_coordinates(frame, date.fromisoformat(first), "sp")
    boundary = fetch_public(f"{base}/{model['assets']['boundary']}")
    result = {
        "public_base": base,
        "manifests": manifests,
        "coordinates": sorted(points),
        "boundary": boundary,
    }
    write(path, result)
    return result


def observations(
    inputs: Path,
    build: Path,
    output: Path,
    radars: Path,
    base: str,
    previous_plan: Path | None = None,
) -> dict:
    reference = context(output, base)
    summary = assemble(inputs, build)
    public = output / "public"
    boundary = output / "boundary.geojson"
    write(boundary, reference["boundary"])
    write(public / "latest/forecast.json", reference["manifests"]["forecast"])
    reuse = {}
    if previous_plan:
        from .mixture_publish import verified_plan

        for record in verified_plan(previous_plan)["objects"]:
            relative = record["key"].removeprefix(OBJECT_PREFIX + "/")
            if "/details/" in relative:
                identity = "details/" + relative.split("/details/", 1)[1]
                reuse[identity] = {"path": relative, "sha256": record["sha256"]}
    manifest = build_historical_products(
        build / "analysis",
        public,
        radars_path=radars,
        boundary_source=boundary,
        expected_latest_date=summary["complete_local_date_through"],
        dataset_id=DATASET_ID,
        detail_receipts=build / "receipts.json",
        colour_scales=reference["manifests"]["historical"]["colour_scales"],
        reuse_details=reuse,
    )
    plan = build_publication_plan(
        public, output / "observation-publication.json", products=("historical-mixture",)
    )
    return {"latest": manifest["latest_date"], "objects": plan["object_count"]}


def prepare_predictions(component: Path, grids: Path, output: Path, base: str) -> dict:
    path = output / "prediction-plan.json"
    if path.exists():
        raise FileExistsError(path)
    authority = public_provenance(component)
    reference = context(output, base)
    paths = validate_grid_archive(grids)
    plan = {
        "component_manifest": str(component),
        "component_manifest_sha256": authority["component_manifest_sha256"],
        "coordinates": reference["coordinates"],
        "days": [
            {"date": day, "grid": str(grid), "sha256": sha256(grid)}
            for day, grid in zip(qualified_dates(), paths)
        ],
    }
    write(path, plan)
    return {"days": len(paths), "plan": str(path)}


def predict_day(plan_path: Path, output: Path, script: Path, index: int) -> dict:
    plan = json.loads(plan_path.read_text())
    day = plan["days"][index]
    folder = output / day["date"]
    receipt = folder / "verified.json"
    if receipt.exists():
        previous = json.loads(receipt.read_text())
        if previous["plan_sha256"] != sha256(plan_path) or any(
            sha256(folder / name) != value for name, value in previous["outputs"].items()
        ):
            raise ValueError("prediction receipt changed")
        return previous
    component = Path(plan["component_manifest"])
    grid = Path(day["grid"])
    if sha256(component) != plan["component_manifest_sha256"] or sha256(grid) != day["sha256"]:
        raise ValueError("prediction input authority changed")
    points = {tuple(point) for point in plan["coordinates"]}
    target = date.fromisoformat(day["date"])
    validate_grid_day(grid, target, points)
    subprocess.run(
        ["Rscript", str(script), str(component), str(grid), str(folder)],
        check=True,
        env={
            **os.environ,
            "BIRDCAST_UK_EXPECTED_COMPONENT_MANIFEST_SHA256": plan["component_manifest_sha256"],
        },
    )
    if (folder / "component-manifest.sha256").read_text().strip() != plan[
        "component_manifest_sha256"
    ]:
        raise ValueError("prediction authority sidecar mismatch")
    outputs = {}
    for pulse in ("lp", "sp"):
        source = folder / f"predictions_wide_{pulse}.csv"
        assets, _, _, _, _ = _stream_wide_daily_assets(
            source, folder / "validated", pulse=pulse, model_family="gamm"
        )
        if (
            set(assets) != {day["date"]}
            or frame_coordinates(
                json.loads((folder / "validated" / assets[day["date"]]).read_text()), target, pulse
            )
            != points
        ):
            raise ValueError("prediction grid/date differs from frozen reference")
        outputs[source.name] = sha256(source)
    result = {"date": day["date"], "outputs": outputs, "plan_sha256": sha256(plan_path)}
    write(receipt, result)
    return result


def public_evaluation(later: dict) -> dict:
    if (
        not LAST_DAY < later["period"][0] <= later["period"][1]
        or later["inputs"].get("independent_of_training_dates") is not True
    ):
        raise ValueError("later-period evaluation overlaps training or has no date authority")
    result = {
        key: later[key]
        for key in ("period", "paired_radar_hours", "metrics", "interpretation", "authorities")
    }
    inputs = later["inputs"]
    result["inputs"] = {
        key: inputs[key]
        for key in (
            "input_sha256",
            "sites_sha256",
            "observations_sha256",
            "independent_of_training_dates",
        )
    }
    fields = {
        "ok",
        "row_count",
        "radar_count",
        "first_time_utc",
        "last_time_utc",
        "unmatched_observed_count",
        "unmatched_era5_count",
        "integrity_error_count",
    }
    result["inputs"]["joins"] = {
        name: {key: value for key, value in diagnostics.items() if key in fields}
        for name, diagnostics in inputs["joins"].items()
    }
    return result


def models(
    plan_path: Path, predictions: Path, component: Path, output: Path, base: str, evaluation: Path
) -> dict:
    plan = json.loads(plan_path.read_text())
    if sha256(component) != plan["component_manifest_sha256"]:
        raise ValueError("component authority changed")
    merged = output / "merged"
    merged.mkdir(parents=True, exist_ok=True)
    for pulse in ("lp", "sp"):
        with (merged / f"{pulse}.csv").open("w", newline="") as stream:
            writer, header = None, None
            for day in plan["days"]:
                folder = predictions / day["date"]
                receipt = json.loads((folder / "verified.json").read_text())
                source = folder / f"predictions_wide_{pulse}.csv"
                if (
                    receipt["plan_sha256"] != sha256(plan_path)
                    or sha256(source) != receipt["outputs"][source.name]
                ):
                    raise ValueError("unverified daily predictions")
                with source.open(newline="") as source_stream:
                    reader = csv.reader(source_stream)
                    columns = next(reader)
                    if header is None:
                        header, writer = columns, csv.writer(stream)
                        writer.writerow(header)
                    elif columns != header:
                        raise ValueError("prediction schema changed")
                    writer.writerows(reader)
    reference = context(output, base)
    authority = json.loads(component.read_text())
    later = json.loads(evaluation.read_text())
    if later["authorities"]["mixture"] != sha256(component) or later["paired_radar_hours"] < 1:
        raise ValueError("later-period evaluation uses another model or has no paired rows")
    validation = {
        **json.loads(component.with_name("validation.json").read_text()),
        "selected_model_family": "gamm",
        "limitations": authority["limitations"],
        "temporal_terms": ["day_of_year", "utc_hour"],
        "later_period": public_evaluation(later),
    }
    write(output / "validation.json", validation)
    public = output / "public"
    write(public / "latest/forecast.json", reference["manifests"]["forecast"])
    write(public / "assets/uk-boundary.geojson", reference["boundary"])
    manifest = publish_wide_reanalysis(
        lp_csv=merged / "lp.csv",
        sp_csv=merged / "sp.csv",
        comparison=output / "validation.json",
        output_root=public,
        model_family="gamm",
        component_manifest=component,
        dataset_id=DATASET_ID,
        colour_scales=reference["manifests"]["gam-era5"]["colour_scales"],
    )
    publication = build_publication_plan(
        public, output / "model-publication.json", products=("gam-era5-mixture",)
    )
    return {"latest": manifest["latest_time_utc"], "objects": publication["object_count"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("observations", "prepare-predictions", "predict-day", "models")
    )
    for name in (
        "inputs",
        "build",
        "radars",
        "component",
        "grids",
        "plan",
        "script",
        "predictions",
        "evaluation",
    ):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base", default=f"{DEFAULT_PUBLIC_BASE_URL}/{OBJECT_PREFIX}")
    parser.add_argument(
        "--index", type=int, default=int(os.environ.get("SLURM_ARRAY_TASK_ID", "0"))
    )
    args = parser.parse_args()
    if args.action == "observations":
        result = observations(args.inputs, args.build, args.output, args.radars, args.base)
    elif args.action == "prepare-predictions":
        result = prepare_predictions(args.component, args.grids, args.output, args.base)
    elif args.action == "predict-day":
        result = predict_day(args.plan, args.output, args.script, args.index)
    else:
        result = models(
            args.plan, args.predictions, args.component, args.output, args.base, args.evaluation
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
