"""Extend frozen mixture maps using already published Original ERA5 grid inputs."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

from .config import DEFAULT_BUCKET, DEFAULT_PUBLIC_BASE_URL, OBJECT_PREFIX
from .mixture_archive import sha256, write
from .mixture_models import public_provenance
from .mixture_publication import validate_model
from .mixture_publish import publish
from .model_cycle import fetch_public, frame_coordinates, stage_extension, validate_grid_day
from .publication import build_model_extension_plan
from .static_artifacts import utc_now


def find_verified_grid(
    original_state: Path, original: dict, day: date, base: str, coordinates: set
) -> Path | None:
    """Reuse the exact weather bytes behind the independently published day."""
    asset = original["assets"]["sp"][day.isoformat()]
    source = fetch_public(base + "/" + asset.split("/daily/", 1)[0] + "/source.json")
    expected = source.get("grid_sha256")
    if not expected:
        raise ValueError("Original daily weather provenance is missing")
    for path in sorted((original_state / "runs").glob(day.strftime("%Y%m%d") + "-*/grid.csv")):
        if not path.is_symlink() and sha256(path) == expected:
            validate_grid_day(path, day, coordinates)
            return path
    return None


def run(args: argparse.Namespace) -> dict:
    base = args.base.rstrip("/") + "/" + OBJECT_PREFIX
    original = fetch_public(base + "/latest/gam-era5.json")
    previous = fetch_public(base + "/latest/gam-era5-mixture.json")
    validate_model(previous)
    authority = public_provenance(args.component)
    if authority != previous["component_provenance"]:
        raise ValueError("mixture model files differ from the public frozen authority")
    last = date.fromisoformat(previous["latest_time_utc"][:10])
    target = date.fromisoformat(original["latest_time_utc"][:10])
    coordinates = None
    for pulse in ("lp", "sp"):
        points = frame_coordinates(
            fetch_public(base + "/" + previous["assets"][pulse][last.isoformat()]), last, pulse
        )
        if coordinates is not None and points != coordinates:
            raise ValueError("public mixture pulse grids differ")
        coordinates = points
    status = {
        "state": "public_verified",
        "checked_at_utc": utc_now(),
        "published_through": last.isoformat(),
        "available_weather_through": target.isoformat(),
        "published_days": 0,
    }
    for offset in range(1, min(args.max_days, (target - last).days) + 1):
        day = last + timedelta(days=offset)
        grid = find_verified_grid(args.original_state, original, day, base, coordinates)
        if grid is None:
            status.update(state="waiting_for_retained_grid", waiting_for_date=day.isoformat())
            break
        directory = args.state_root / "runs" / (day.strftime("%Y%m%d") + "-" + uuid4().hex[:8])
        directory.mkdir(parents=True)
        predictions = directory / "predictions"
        expected = authority["component_manifest_sha256"]
        subprocess.run(
            ["Rscript", str(args.script), str(args.component), str(grid), str(predictions)],
            check=True,
            env={**os.environ, "BIRDCAST_UK_EXPECTED_COMPONENT_MANIFEST_SHA256": expected},
        )
        if (predictions / "component-manifest.sha256").read_text().strip() != expected:
            raise ValueError("prediction authority mismatch")
        public = directory / "public"
        current = stage_extension(
            previous=previous,
            day=day,
            predictions=predictions,
            output_root=public,
            coordinates=coordinates,
            provenance={
                "grid_sha256": sha256(grid),
                "weather_source": "same verified grid as Original",
            },
            product="gam-era5-mixture",
        )
        plan = directory / "publication.json"
        build_model_extension_plan(public, plan, product="gam-era5-mixture")
        # The uploader compares public latest with this exact saved snapshot.
        if fetch_public(base + "/latest/gam-era5-mixture.json") != previous:
            raise RuntimeError("mixture public base changed during prediction")
        publish(plan, config=args.s3cmd_config, base=args.base, bucket=args.bucket)
        previous = current
        status.update(
            published_through=day.isoformat(),
            published_days=offset,
            checked_at_utc=utc_now(),
            publication_plan=str(plan),
        )
        write(args.state_root / "status.json", status)
    status["caught_up"] = status["published_through"] >= target.isoformat()
    write(args.state_root / "status.json", status)
    return status


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("state-root", "original-state", "component", "script", "s3cmd-config"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--base", default=DEFAULT_PUBLIC_BASE_URL)
    parser.add_argument("--bucket", default=DEFAULT_BUCKET)
    parser.add_argument("--max-days", type=int, default=60)
    args = parser.parse_args()
    if not 1 <= args.max_days <= 90:
        parser.error("max-days must be 1-90")
    args.state_root.mkdir(parents=True, exist_ok=True)
    with (args.state_root / "cycle.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(json.dumps(run(args)))


if __name__ == "__main__":
    main()
