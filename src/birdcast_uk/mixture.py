"""Canonical interpretation of the separately archived default bioRad mixture.

bioRad 0.12 updates u/v but leaves the input ff/dd columns in its data frame.
All downstream consumers must use this adapter before computing traffic.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

DATASET_ID = "mixture-default"
ADAPTER_VERSION = "mixture-ground-vector-v1"
DEFAULTS = {
    "slow": 1,
    "fast": 8,
    "drop_slow_component": True,
    "drop_missing": False,
    "keep_mixture": False,
}
STATUSES = ("corrected", "retained_uncorrected", "missing")


def number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def is_mixture(row: dict) -> bool:
    return all(key in row for key in ("source_radar", "source_datetime", "wind_status", "f"))


def normalize(row: dict) -> dict:
    """Return a new row; retain density fallback but never stale speed/direction."""
    if not is_mixture(row):
        return row
    result = dict(row)
    u, v = number(row.get("u")), number(row.get("v"))
    result["ff"] = math.hypot(u, v) if u is not None and v is not None else None
    result["dd"] = (
        math.degrees(math.atan2(u, v)) % 360
        if u is not None and v is not None and (u or v)
        else None
    )
    result["dbz_all"] = row.get("dbz_all", row.get("DBZH"))
    density = number(row.get("dens"))
    fraction = number(row.get("f"))
    if fraction is not None and not 0 <= fraction <= 1:
        raise ValueError("mixture fraction outside [0, 1]")
    result["mixture_status"] = (
        "missing"
        if density is None or density < 0
        else "corrected"
        if fraction is not None
        else "retained_uncorrected"
    )
    result["dataset_id"] = DATASET_ID
    return result


def coverage(rows: list[dict], altitude_min_m: float = 200, altitude_max_m: float = 4000) -> dict:
    counts = Counter({status: 0 for status in STATUSES})
    for row in rows:
        height = number(row.get("height"))
        if height is None or not altitude_min_m <= height <= altitude_max_m:
            continue
        if str(row.get("gap")).lower() in {"true", "1"}:
            continue
        counts[normalize(row)["mixture_status"]] += 1
    return coverage_summary(counts)


def coverage_summary(counts: dict) -> dict:
    values = {key: int(counts.get(key, 0)) for key in STATUSES}
    contributing = values["corrected"] + values["retained_uncorrected"]
    return {
        **values,
        "contributing_layers": contributing,
        "correction_fraction": values["corrected"] / contributing if contributing else None,
    }
