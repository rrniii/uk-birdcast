"""Frozen, verified mixture inputs and bounded radar-year dashboard workers."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from collections import defaultdict
from datetime import date
from pathlib import Path

from . import historical_statistics as stats
from .mixture import ADAPTER_VERSION, DATASET_ID, DEFAULTS, coverage, normalize, number
from .observed import _hourly_rows, _profiles_from_rows
from .static_artifacts import utc_now


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n")
    temporary.replace(path)


def freeze(manifests: list[Path], output: Path) -> dict:
    groups = defaultdict(list)
    seen = {}
    for manifest in manifests:
        archive = json.loads(manifest.read_text())
        for group in archive["groups"]:
            verified = Path(group["receipt_dir"]) / "verified.jsonl"
            records = [json.loads(line) for line in verified.read_text().splitlines()]
            if len(records) != group["files"]:
                raise ValueError(f"incomplete verification: {verified}")
            with Path(group["file_list"]).open(newline="") as stream:
                planned = list(csv.DictReader(stream, delimiter="\t"))
            if len(records) != len(planned):
                raise ValueError(f"verification count differs from group: {verified}")
            for record, expected in zip(records, planned):
                if any(record[key] != expected[key] for key in ("source", "wind", "output")):
                    raise ValueError(f"verification differs from plan: {verified}")
                path = Path(record["output"])
                key = str(path)
                if key in seen:
                    if seen[key] != record["output_sha256"]:
                        raise ValueError(f"conflicting mixture revisions: {path}")
                    continue
                seen[key] = record["output_sha256"]
                groups[(group["radar"], group["year"])].append(record)
    result = {
        "schema_version": "mixture-dashboard-input-v1",
        "dataset_id": DATASET_ID,
        "adapter_version": ADAPTER_VERSION,
        "bioRad_defaults": DEFAULTS,
        "created_at_utc": utc_now(),
        "source_manifests": [str(p) for p in manifests],
        "source_files": len(seen),
        "groups": [
            {"radar": radar, "year": year, "files": sorted(rows, key=lambda r: r["output"])}
            for (radar, year), rows in sorted(groups.items())
        ],
    }
    if not seen:
        raise ValueError("no verified mixture inputs")
    if output.exists():
        raise FileExistsError(output)
    write(output, result)
    return {"source_files": len(seen), "groups": len(groups)}


def process_file(record: dict, radar: str, detail_root: Path, daily: dict) -> tuple[dict, list]:
    source, wind, mixture = (Path(record[k]) for k in ("source", "wind", "output"))
    provenance = json.loads(wind.with_suffix(".provenance.json").read_text())
    for key, field in (("source_sha256", "source_sha256"), ("wind_sha256", "csv_sha256")):
        if key in record and record[key] != provenance[field]:
            raise ValueError("frozen mixture input provenance changed")
    checks = (
        (source, provenance["source_sha256"]),
        (wind, provenance["csv_sha256"]),
        (mixture, record["output_sha256"]),
    )
    for path, expected in checks:
        if sha256(path) != expected:
            raise ValueError(f"input checksum changed: {path}")
    match = stats.FILE_RE.fullmatch(mixture.name)
    if not match:
        raise ValueError(f"invalid source filename: {mixture.name}")
    pulse, stamp = match["pulse"], match["date"]
    with mixture.open(newline="") as stream:
        rows = [normalize({**row, "pulse": pulse}) for row in csv.DictReader(stream)]
    if len(rows) != record["rows"]:
        raise ValueError(f"input row count changed: {mixture}")
    counts = stats.summarize_file(mixture, radar, pulse, "dens", 200, 4000, False, daily)
    profiles = _profiles_from_rows(rows, altitude_min_m=200, altitude_max_m=4000)
    hourly = _hourly_rows(profiles, include_phenology=False)
    by_hour = defaultdict(list)
    for row in rows:
        by_hour[str(row["datetime"])[:13].replace(" ", "T")].append(row)
    for hour in hourly:
        hour["mixture_coverage"] = coverage(by_hour[hour["time_utc"][:13]])
    fields = ("height", "dens", "eta", "ff", "dd", "u", "v", "sd_vvp", "dbz_all", "f")
    compact = [
        {
            **{key: number(row.get(key)) for key in fields},
            "datetime": row["datetime"],
            "gap": str(row.get("gap")).lower() == "true",
            "mixture_status": row["mixture_status"],
        }
        for row in rows
    ]
    detail = detail_root / radar / stamp[:4] / f"{stamp}_{pulse}.json"
    identity = {
        "source_sha256": checks[0][1],
        "wind_sha256": checks[1][1],
        "mixture_sha256": checks[2][1],
        "adapter_version": ADAPTER_VERSION,
    }
    write(
        detail,
        {
            "schema_version": "mixture-radar-detail-v1",
            "dataset_id": DATASET_ID,
            "radar": radar,
            "pulse": pulse,
            "date": f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}",
            "provenance": identity,
            "coverage": coverage(rows),
            "rows": compact,
        },
    )
    return {
        **identity,
        "source": str(source),
        "wind": str(wind),
        "mixture": str(mixture),
        "detail": str(detail),
        "detail_sha256": sha256(detail),
        "rows": counts["rows"],
        "profiles": counts["profiles"],
        "radar": radar,
        "pulse": pulse,
        "date": stamp,
        "coverage": coverage(rows),
    }, hourly


def worker(manifest: Path, output: Path, index: int) -> dict:
    frozen = json.loads(manifest.read_text())
    group = frozen["groups"][index]
    group_dir = output / "groups" / f"{index:03d}"
    group_dir.mkdir(parents=True, exist_ok=True)
    daily = {}
    receipts = []
    hourly_path = group_dir / "hourly.jsonl"
    # The completed group manifest is written last. Interrupted groups are never consumed.
    result_path = group_dir / "result.json"
    if result_path.exists():
        previous = json.loads(result_path.read_text())
        if previous.get("manifest_sha256") != sha256(manifest):
            raise ValueError("group belongs to a different input manifest")
        return previous
    with hourly_path.open("w") as stream:
        for index_in_group, record in enumerate(group["files"], 1):
            receipt, hourly = process_file(record, group["radar"], output / "details", daily)
            receipts.append(receipt)
            for row in hourly:
                stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
            if index_in_group % 50 == 0:
                print(json.dumps({"group": index, "files": index_in_group}), flush=True)
    for values in daily.values():
        values["source_dates"] = sorted(values["source_dates"])
    write(group_dir / "daily.json", [[list(key), values] for key, values in sorted(daily.items())])
    write(group_dir / "receipts.json", receipts)
    result = {
        "state": "complete",
        "group": index,
        "files": len(receipts),
        "manifest_sha256": sha256(manifest),
        "adapter_version": ADAPTER_VERSION,
        "hourly_sha256": sha256(hourly_path),
        "finished_at_utc": utc_now(),
    }
    write(result_path, result)
    return result


def assemble(manifest: Path, output: Path, published_end: date | None = None) -> dict:
    frozen = json.loads(manifest.read_text())
    daily, coverage_rows, receipts = {}, {}, []
    for index, group in enumerate(frozen["groups"]):
        group_dir = output / "groups" / f"{index:03d}"
        result = json.loads((group_dir / "result.json").read_text())
        if result["files"] != len(group["files"]) or result["manifest_sha256"] != sha256(manifest):
            raise ValueError(f"incomplete or stale group {index}")
        for key, values in json.loads((group_dir / "daily.json").read_text()):
            if published_end and key[4] > published_end.isoformat():
                continue
            accumulator = daily.setdefault(tuple(key), stats.empty_accumulator())
            for field, value in values.items():
                if field == "source_dates":
                    accumulator.setdefault(field, set()).update(value)
                else:
                    accumulator[field] += value
        records = json.loads((group_dir / "receipts.json").read_text())
        receipts.extend(records)
        for record in records:
            key = (record["radar"], group["year"], record["pulse"])
            acc = coverage_rows.setdefault(
                key,
                {
                    "radar": key[0],
                    "year": key[1],
                    "pulse": key[2],
                    "file_count": 0,
                    "row_count": 0,
                    "profile_count": 0,
                    "failed_file_count": 0,
                    "first_date": record["date"],
                    "last_date": record["date"],
                },
            )
            acc["file_count"] += 1
            acc["row_count"] += record["rows"]
            acc["profile_count"] += record["profiles"]
            acc["first_date"] = min(acc["first_date"], record["date"])
            acc["last_date"] = max(acc["last_date"], record["date"])
    rows = stats.finalize_daily_rows(daily)
    radars = {g["radar"] for g in frozen["groups"]}
    present = {(r["radar"], r["pulse"], r["date"]) for r in receipts}
    usable = {(r["radar"], r["pulse"], r["date"]) for r in rows if r["row_count_used"]}
    from datetime import timedelta

    if published_end is None:
        for candidate in sorted({r["date"] for r in rows}, reverse=True):
            day = date.fromisoformat(candidate)
            if all(
                (radar, pulse, candidate) in usable
                and all(
                    (radar, pulse, (day + timedelta(days=offset)).strftime("%Y%m%d")) in present
                    for offset in (-1, 0, 1)
                )
                for radar in radars
                for pulse in ("lp", "sp")
            ):
                published_end = day
                break
        if published_end is None:
            raise ValueError("no complete all-radar local-day boundary")
        rows = [r for r in rows if r["date"] <= published_end.isoformat()]
    if not rows or max(row["date"] for row in rows) != published_end.isoformat():
        raise ValueError("declared local-day boundary is not covered")
    for radar in radars:
        for pulse in ("lp", "sp"):
            if (radar, pulse, published_end.isoformat()) not in usable:
                raise ValueError(f"no usable latest-day observations: {radar}/{pulse}")
            for offset in (-1, 0, 1):
                stamp = (published_end + timedelta(days=offset)).strftime("%Y%m%d")
                if (radar, pulse, stamp) not in present:
                    raise ValueError(f"incomplete UTC boundary: {radar}/{pulse}/{stamp}")
    valid = [r for r in rows if r["row_count_used"]]
    for row in rows:
        if not row["row_count_used"]:
            for key in (
                "vid_birds_per_km2",
                "mean_vid_birds_per_km2_per_profile",
                "eta_integrated",
                "mean_weighted_height_m",
                "mean_ff_ms",
            ):
                row[key] = ""
    analysis = output / "analysis"
    analysis.mkdir(exist_ok=True)
    for name, data in (
        ("daily_totals", rows),
        ("network_annual_seasonal_totals", stats.aggregate_network(stats.aggregate_annual(valid))),
        ("phenology", stats.phenology(valid)),
        ("coverage", list(coverage_rows.values())),
    ):
        # Empty coverage counters remain zero in a mixed schema.
        keys = list(dict.fromkeys(key for row in data for key in row))
        with (analysis / f"{name}.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=keys)
            writer.writeheader()
            writer.writerows(data)
    summary = {
        "finished_at": utc_now(),
        "failure_count": 0,
        "metric": "dens",
        "alt_min_m": 200,
        "alt_max_m": 4000,
        "trend_end_year": 2025,
        "primary_gap_handling": "exclude_gap_rows",
        "inclusive_end_date": max(r["date"] for r in receipts),
        "complete_local_date_through": published_end.isoformat(),
        "files_seen": len(receipts),
        "profiles_seen": sum(r["profiles"] for r in receipts),
        "rows_seen": sum(r["rows"] for r in receipts),
        "dataset_id": DATASET_ID,
        "adapter_version": ADAPTER_VERSION,
        "input_snapshot_sha256": sha256(manifest),
        "bioRad_defaults": DEFAULTS,
    }
    write(analysis / "analysis_summary.json", summary)
    write(output / "receipts.json", receipts)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "worker", "assemble"))
    parser.add_argument("--archive-manifest", type=Path, action="append")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--index", type=int, default=int(os.environ.get("SLURM_ARRAY_TASK_ID", "0"))
    )
    parser.add_argument("--published-end", type=date.fromisoformat)
    args = parser.parse_args()
    if args.action == "freeze":
        result = freeze(args.archive_manifest, args.manifest)
    elif args.action == "worker":
        result = worker(args.manifest, args.output, args.index)
    else:
        result = assemble(args.manifest, args.output, args.published_end)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
