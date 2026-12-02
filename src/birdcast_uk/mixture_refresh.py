"""Incremental default mixture processing after a verified ERA5 wind update."""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
import shutil
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from .mixture_archive import sha256, worker, write
from .mixture_delivery import observations
from .mixture_publish import publish, verified_plan, verify_object
from .static_artifacts import utc_now


def identities(inputs: Path, build: Path) -> tuple[dict, dict]:
    frozen = json.loads(inputs.read_text())
    receipts = {}
    for index, group in enumerate(frozen["groups"]):
        folder = build / "groups" / f"{index:03d}"
        result = json.loads((folder / "result.json").read_text())
        if result["manifest_sha256"] != sha256(inputs) or result["files"] != len(group["files"]):
            raise ValueError("incremental base group is incomplete")
        for record in json.loads((folder / "receipts.json").read_text()):
            receipts[record["mixture"]] = record
    if len(receipts) != frozen["source_files"]:
        raise ValueError("incremental base does not reconcile")
    return frozen, receipts


def changed_files(wind_manifest: Path, previous: dict) -> list[dict]:
    """Hash only the radar/date scope independently verified by the wind job."""
    wind = json.loads(wind_manifest.read_text())
    vpts = Path(wind["vpts_root"])
    if vpts.name == "current_ci_le4_range5_35km":
        vpts = vpts / "single-site"
    variant = vpts.parent.name
    if variant != "current_ci_le4_range5_35km" or vpts.name != "single-site":
        raise ValueError("recurring mixture requires the separate 5-35 km baseline")
    wind_root = Path(wind["wind_root"]) / "matched" / variant / "single-site"
    mixture_root = vpts.parent.parent / (variant + "_mixture") / "single-site"
    changed = []
    for scope in wind["verify"]:
        found = []
        for source in sorted((vpts / scope["radar"]).glob("*/*_vpts.csv")):
            stamp = source.name[:8]
            if not scope["start"].replace("-", "") <= stamp <= scope["end"].replace("-", ""):
                continue
            found.append(source)
            relative = source.relative_to(vpts)
            breeze = (wind_root / relative).with_name(
                source.name.replace("_vpts.csv", "_era5_wind.csv")
            )
            output = mixture_root / relative
            provenance = json.loads(breeze.with_suffix(".provenance.json").read_text())
            source_hash, wind_hash = sha256(source), sha256(breeze)
            if source_hash != provenance["source_sha256"] or wind_hash != provenance["csv_sha256"]:
                raise ValueError("wind companion input hashes changed after verification")
            old = previous.get(str(output))
            if (
                old
                and old["source_sha256"] == source_hash
                and old["wind_sha256"] == wind_hash
                and output.is_file()
                and sha256(output) == old["mixture_sha256"]
            ):
                continue
            changed.append(
                {
                    "source": str(source),
                    "wind": str(breeze),
                    "output": str(output),
                    "source_sha256": source_hash,
                    "wind_sha256": wind_hash,
                    "radar": scope["radar"],
                    "year": int(stamp[:4]),
                }
            )
        if len(found) != scope["files"]:
            raise ValueError(f"source count changed since wind verification: {scope['radar']}")
    return changed


def build_changes(changed: list[dict], run: Path, pipeline: Path) -> list[dict]:
    groups = defaultdict(list)
    for record in changed:
        groups[record["radar"], record["year"]].append(record)
    manifest = {"groups": []}
    for index, ((radar, year), files) in enumerate(sorted(groups.items())):
        folder = run / "mixture" / f"{index:03d}"
        folder.mkdir(parents=True)
        table = folder / "files.tsv"
        with table.open("w", newline="") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=["source", "wind", "output"],
                delimiter="\t",
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(files)
        manifest["groups"].append(
            {
                "radar": radar,
                "year": year,
                "file_list": str(table),
                "receipt_dir": str(folder / "receipts"),
                "files": len(files),
            }
        )
    path = run / "mixture-manifest.json"
    write(path, manifest)
    scripts = pipeline / "tools/jasmin_biorad_products"

    def process(index):
        group = manifest["groups"][index]
        subprocess.run(
            [
                "Rscript",
                str(scripts / "run_mixture_archive.R"),
                group["file_list"],
                group["receipt_dir"],
            ],
            check=True,
        )
        subprocess.run(
            [os.sys.executable, str(scripts / "verify_mixture_archive.py"), str(path)],
            check=True,
            env={**os.environ, "SLURM_ARRAY_TASK_ID": str(index)},
        )
        return [
            json.loads(line)
            for line in (Path(group["receipt_dir"]) / "verified.jsonl").read_text().splitlines()
        ]

    records = []
    expected = {row["output"]: row for row in changed}
    with ThreadPoolExecutor(max_workers=4) as executor:
        for results in executor.map(process, range(len(groups))):
            for result in results:
                frozen = expected[result["output"]]
                if any(
                    sha256(Path(result[key])) != frozen[key + "_sha256"]
                    for key in ("source", "wind")
                ):
                    raise ValueError("mixture input changed during processing")
                result.update(
                    source_sha256=frozen["source_sha256"], wind_sha256=frozen["wind_sha256"]
                )
                records.append(result)
    return records


def seed_groups(
    previous_inputs: Path, previous_build: Path, inputs: Path, build: Path
) -> list[int]:
    previous = json.loads(previous_inputs.read_text())
    current = json.loads(inputs.read_text())
    old = {(g["radar"], g["year"]): (i, g) for i, g in enumerate(previous["groups"])}
    pending = []
    for index, group in enumerate(current["groups"]):
        prior = old.get((group["radar"], group["year"]))
        if prior is None or group["files"] != prior[1]["files"]:
            pending.append(index)
            continue
        source = previous_build / "groups" / f"{prior[0]:03d}"
        target = build / "groups" / f"{index:03d}"
        target.mkdir(parents=True)
        result = json.loads((source / "result.json").read_text())
        if (
            result["manifest_sha256"] != sha256(previous_inputs)
            or sha256(source / "hourly.jsonl") != result["hourly_sha256"]
        ):
            raise ValueError("unchanged group cache is invalid")
        for name in ("hourly.jsonl", "daily.json", "receipts.json"):
            shutil.copyfile(source / name, target / name)
        result.update(group=index, manifest_sha256=sha256(inputs), reused_from=str(source))
        write(target / "result.json", result)
    return pending


def refresh(args: argparse.Namespace) -> dict:
    previous = json.loads(args.state.read_text())
    if previous.get("state") != "public_verified":
        raise ValueError("recurring processing requires a verified published baseline")
    inputs, build = Path(previous["inputs"]), Path(previous["build"])
    frozen, receipts = identities(inputs, build)
    changed = changed_files(args.wind_manifest, receipts)
    if not changed:
        plan = verified_plan(Path(previous["publication_plan"]))
        tail = max(record["date"] for record in receipts.values())
        check = [
            obj
            for obj in plan["objects"]
            if obj["key"].endswith("/latest/historical-mixture.json") or f"/{tail}_" in obj["key"]
        ]
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(verify_object, check, [args.base.rsplit("/", 1)[0]] * len(check)))
        result = {
            **previous,
            "checked_at_utc": utc_now(),
            "changed_files": 0,
            "wind_manifest_sha256": sha256(args.wind_manifest),
        }
        write(args.state, result)
        return result
    run = (
        args.state.parent
        / "runs"
        / (utc_now().replace(":", "").replace("-", "") + "-" + uuid4().hex[:8])
    )
    run.mkdir(parents=True)
    write(run / "changed-inputs.json", changed)
    replacements = build_changes(changed, run, args.pipeline)
    updated = {row["output"]: row for group in frozen["groups"] for row in group["files"]}
    updated.update({row["output"]: row for row in replacements})
    groups = defaultdict(list)
    for row in updated.values():
        path = Path(row["output"])
        groups[path.parent.parent.name, int(path.parent.name)].append(row)
    frozen.update(
        created_at_utc=utc_now(),
        source_files=len(updated),
        previous_input_sha256=sha256(inputs),
        groups=[
            {"radar": radar, "year": year, "files": sorted(rows, key=lambda r: r["output"])}
            for (radar, year), rows in sorted(groups.items())
        ],
    )
    new_inputs, new_build = run / "inputs.json", run / "build"
    write(new_inputs, frozen)
    pending = seed_groups(inputs, build, new_inputs, new_build)
    # The batch allocation reserves eight CPUs; four bounded workers share it.
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(max_workers=4) as executor:
        list(executor.map(worker, [new_inputs] * len(pending), [new_build] * len(pending), pending))
    previous_plan = Path(previous["publication_plan"])
    summary = observations(
        new_inputs, new_build, run / "delivery", args.radars, args.base, previous_plan
    )
    publication_plan = run / "delivery/observation-publication.json"
    result = publish(
        publication_plan,
        config=args.s3cmd_config,
        base=args.base.rsplit("/", 1)[0],
        bucket=args.bucket,
        previous_plan=previous_plan,
    )
    result.update(
        inputs=str(new_inputs),
        build=str(new_build),
        changed_files=len(changed),
        latest=summary["latest"],
        wind_manifest_sha256=sha256(args.wind_manifest),
        publication_plan=str(publication_plan),
        models_verified=previous["models_verified"],
    )
    write(args.state, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("state", "wind-manifest", "pipeline", "radars", "s3cmd-config"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--base", required=True, help="Public URL ending in birdcast-uk")
    parser.add_argument("--bucket", required=True)
    args = parser.parse_args()
    with args.state.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(json.dumps(refresh(args)))


if __name__ == "__main__":
    main()
