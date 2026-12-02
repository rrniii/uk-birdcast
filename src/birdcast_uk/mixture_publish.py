"""Bounded, restartable uploads with public byte verification before promotion."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .config import DEFAULT_BUCKET, DEFAULT_PUBLIC_BASE_URL
from .mixture_archive import sha256, write
from .model_cycle import fetch_public
from .publication import validate_publication_plan
from .static_artifacts import utc_now


def read_pointer(url: str) -> dict | None:
    try:
        return fetch_public(url)
    except HTTPError as exc:
        if exc.code != 404:
            raise
        return None


def verify_object(record: dict, base: str) -> None:
    digest, size = hashlib.sha256(), 0
    with urlopen(
        Request(f"{base.rstrip('/')}/{record['key']}", headers={"Cache-Control": "no-cache"}),
        timeout=90,
    ) as response:
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    if size != record["size"] or digest.hexdigest() != record["sha256"]:
        raise ValueError(f"public bytes differ: {record['key']}")


def verified_plan(path: Path) -> dict:
    receipt = json.loads(path.with_suffix(".published.json").read_text())
    if receipt.get("state") != "public_verified" or receipt.get("plan_sha256") != sha256(path):
        raise ValueError("reusable publication was not verified")
    return json.loads(path.read_text())


def publish(
    plan_path: Path,
    *,
    config: Path,
    base: str,
    bucket: str,
    workers: int = 4,
    previous_plan: Path | None = None,
) -> dict:
    if not 1 <= workers <= 8:
        raise ValueError("publication concurrency must be 1-8")
    plan = validate_publication_plan(plan_path)
    if not set(plan["products"]) <= {"historical-mixture", "gam-era5-mixture"}:
        raise ValueError("mixture uploader cannot publish Original products")
    prefix = plan["object_prefix"]
    pointers = [
        obj
        for obj in plan["objects"]
        if "/latest/" in obj["key"] and not obj["key"].endswith("/forecast.json")
    ]
    if {obj["key"] for obj in pointers} != {f"{prefix}/latest/{p}.json" for p in plan["products"]}:
        raise ValueError("unexpected mutable publication pointers")
    state = plan_path.with_suffix(".upload-state.json")
    if state.exists():
        checkpoint = json.loads(state.read_text())
        if checkpoint["plan_sha256"] != sha256(plan_path):
            raise ValueError("upload belongs to a different plan")
    else:
        checkpoint = {
            "plan_sha256": sha256(plan_path),
            "previous": {obj["key"]: read_pointer(f"{base}/{obj['key']}") for obj in pointers},
        }
        write(state, checkpoint)
    if plan.get("mode") == "model_extension":
        expected_base = json.loads((Path(plan["source_dir"]) / "previous-model.json").read_text())
        if any(checkpoint["previous"][obj["key"]] != expected_base for obj in pointers):
            raise RuntimeError("model extension public base differs from its frozen snapshot")
    forecast_url = f"{base}/{prefix}/latest/forecast.json"
    forecast = fetch_public(forecast_url)
    if forecast.get("mode") != "disabled" or forecast.get("data_available") is not False:
        raise ValueError("forecast no longer disabled")
    reusable = {}
    prior_hash = None
    if previous_plan:
        prior = verified_plan(previous_plan)
        prior_hash = sha256(previous_plan)
        for record in prior["objects"]:
            if "/latest/" in record["key"] and not record["key"].endswith("/forecast.json"):
                if checkpoint["previous"].get(record["key"]) != json.loads(
                    Path(record["source"]).read_text()
                ):
                    raise ValueError("previous verified publication differs from public pointer")
            elif "/latest/" not in record["key"]:
                reusable[record["key"]] = (record["sha256"], record["size"])

    def upload(record: dict) -> dict:
        if sha256(Path(record["source"])) != record["sha256"]:
            raise ValueError("upload source changed")
        if reusable.get(record["key"]) == (record["sha256"], record["size"]):
            return {
                "key": record["key"],
                "sha256": record["sha256"],
                "reused_verified_publication": prior_hash,
            }
        # Already uploaded immutable objects are verified and reused on retry.
        try:
            verify_object(record, base)
        except HTTPError as exc:
            if exc.code != 404:
                raise
        else:
            return {"key": record["key"], "sha256": record["sha256"], "reused": True}
        subprocess.run(
            [
                "s3cmd",
                "-c",
                str(config),
                "put",
                record["source"],
                f"s3://{bucket}/{record['key']}",
                "--acl-public",
                f"--mime-type={record['content_type']}",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        verify_object(record, base)
        return {"key": record["key"], "sha256": record["sha256"], "reused": False}

    assets = [obj for obj in plan["objects"] if "/latest/" not in obj["key"]]
    log = plan_path.with_suffix(".uploaded.jsonl")
    with log.open("a") as stream, ThreadPoolExecutor(max_workers=workers) as executor:
        for start in range(0, len(assets), 200):
            for receipt in executor.map(upload, assets[start : start + 200]):
                stream.write(json.dumps(receipt) + "\n")
            stream.flush()
            print(
                json.dumps(
                    {"verified_objects": min(start + 200, len(assets)), "total": len(assets)}
                ),
                flush=True,
            )
    if fetch_public(forecast_url) != forecast:
        raise RuntimeError("forecast changed during upload")
    for record in pointers:
        current = read_pointer(f"{base}/{record['key']}")
        proposed = json.loads(Path(record["source"]).read_text())
        if current == proposed:
            verify_object(record, base)
            continue
        if current != checkpoint["previous"][record["key"]]:
            raise RuntimeError("public mixture pointer changed; refusing promotion")
        subprocess.run(
            [
                "s3cmd",
                "-c",
                str(config),
                "put",
                record["source"],
                f"s3://{bucket}/{record['key']}",
                "--acl-public",
                "--mime-type=application/json",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        verify_object(record, base)
    result = {
        "state": "public_verified",
        "verified_at_utc": utc_now(),
        "plan_sha256": sha256(plan_path),
        "objects": len(assets) + len(pointers),
        "reused_publication_sha256": prior_hash,
    }
    write(plan_path.with_suffix(".published.json"), result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--s3cmd-config", type=Path, required=True)
    parser.add_argument("--base", default=DEFAULT_PUBLIC_BASE_URL)
    parser.add_argument("--bucket", default=DEFAULT_BUCKET)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    print(
        json.dumps(
            publish(
                args.plan,
                config=args.s3cmd_config,
                base=args.base,
                bucket=args.bucket,
                workers=args.workers,
            )
        )
    )


if __name__ == "__main__":
    main()
