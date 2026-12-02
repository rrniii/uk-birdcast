"""Only explicitly verified derivative detail assets may enter publication."""

from __future__ import annotations

import json
import os
import re
import shutil
from collections import defaultdict
from pathlib import Path

from .mixture import ADAPTER_VERSION, DATASET_ID
from .mixture_archive import sha256, write


def stage_details(receipts_path: Path, staging: Path, prefix: Path) -> dict:
    indexes = defaultdict(list)
    seen = set()
    for receipt in json.loads(receipts_path.read_text()):
        radar, stamp, pulse = (receipt[k] for k in ("radar", "date", "pulse"))
        if (
            not re.fullmatch(r"[a-z0-9-]+", radar)
            or not re.fullmatch(r"[0-9]{8}", stamp)
            or pulse not in {"lp", "sp"}
        ):
            raise ValueError("invalid detail identity")
        relative = Path("details") / radar / stamp[:4] / f"{stamp}_{pulse}.json"
        if relative in seen:
            raise ValueError(f"duplicate detail: {relative}")
        seen.add(relative)
        source = Path(receipt["detail"])
        if source.is_symlink() or sha256(source) != receipt["detail_sha256"]:
            raise ValueError(f"detail changed: {source}")
        target = staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
        indexes[stamp[:4]].append(
            {"path": (prefix / relative).as_posix(), "sha256": receipt["detail_sha256"]}
        )
    result = {}
    for year, files in sorted(indexes.items()):
        relative = Path("detail-indexes") / f"{year}.json"
        write(
            staging / relative,
            {"dataset_id": DATASET_ID, "adapter_version": ADAPTER_VERSION, "files": files},
        )
        result[year] = (prefix / relative).as_posix()
    return result


def validate_details(root: Path, manifest: dict) -> list[str]:
    from .publication import _resolve_public_asset

    prefix = f"archive/historical-mixture/{manifest['release_id']}/"
    expected = prefix + "details/{radar}/{yyyy}/{yyyymmdd}_{pulse}.json"
    if manifest.get("detail_url_template") != expected:
        raise ValueError("invalid mixture detail template")
    paths = []
    for index_path in manifest["assets"]["detail_indexes"].values():
        index = json.loads(_resolve_public_asset(root, index_path).read_text())
        if index.get("dataset_id") != DATASET_ID or index.get("adapter_version") != ADAPTER_VERSION:
            raise ValueError("detail index has wrong dataset/adapter")
        for record in index["files"]:
            relative = record["path"]
            if not relative.startswith(prefix + "details/"):
                raise ValueError("detail asset outside immutable release")
            path = _resolve_public_asset(root, relative)
            if sha256(path) != record["sha256"]:
                raise ValueError(f"detail checksum mismatch: {relative}")
            paths.append(relative)
    if len(paths) != manifest["source"]["files_seen"] or len(paths) != len(set(paths)):
        raise ValueError("detail assets do not reconcile with source files")
    return paths


def validate_model(manifest: dict) -> None:
    """Research previews retain complete-date/grid and numerical publication gates."""
    from .mixture_models import FIRST_DAY, LAST_DAY, SELECTION_ID, TARGETS
    from .selected_model import qualified_dates

    if (
        manifest.get("dataset_id") != DATASET_ID
        or manifest.get("selection_id") != SELECTION_ID
        or manifest.get("research_preview") is not True
        or manifest.get("release_status") != "research-preview"
        or manifest.get("model_family") != "gamm"
        or manifest.get("evidence_window") != [FIRST_DAY, LAST_DAY]
        or manifest.get("pulses") != ["lp", "sp"]
    ):
        raise ValueError("invalid mixture research model identity")
    authority = manifest.get("component_provenance", {})
    if not re.fullmatch(r"[0-9a-f]{64}", authority.get("component_manifest_sha256", "")):
        raise ValueError("missing mixture model authority hash")
    components = authority.get("components", {})
    if set(components) != {"lp", "sp"}:
        raise ValueError("missing mixture model pulses")
    for pulse in ("lp", "sp"):
        if set(components[pulse]) != set(TARGETS):
            raise ValueError("missing mixture model components")
        for component in components[pulse].values():
            if not re.fullmatch(r"[0-9a-f]{64}", component.get("sha256", "")):
                raise ValueError("invalid mixture model component hash")
    prefix = manifest.get("archive_prefix", "")
    if not re.fullmatch(r"archive/reanalysis/gam-era5-mixture/[A-Za-z0-9_-]+", prefix):
        raise ValueError("invalid mixture model archive prefix")
    assets = manifest.get("assets", {})
    if set(assets) != {"lp", "sp", "boundary"}:
        raise ValueError("invalid mixture model assets")
    expected = qualified_dates()
    for pulse in ("lp", "sp"):
        if sorted(assets[pulse]) != expected:
            raise ValueError("incomplete mixture model dates")
        for day, asset in assets[pulse].items():
            if asset != f"{prefix}/daily/{pulse}/{day.replace('-', '')}.json":
                raise ValueError("mixture model asset outside immutable release")
    for key, suffix in (("comparison", "validation.json"), ("source", "source.json")):
        if manifest.get(key) != f"{prefix}/{suffix}":
            raise ValueError("invalid mixture model provenance asset")
    if assets["boundary"] != f"{prefix}/uk-boundary.geojson":
        raise ValueError("invalid mixture model boundary")
    if (
        manifest.get("first_time_utc") != FIRST_DAY + "T00:00:00Z"
        or manifest.get("latest_time_utc") != LAST_DAY + "T23:00:00Z"
    ):
        raise ValueError("incomplete mixture model time coverage")
