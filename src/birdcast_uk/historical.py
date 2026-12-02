"""Build browser-ready historical VPTS reanalysis products."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
from collections import defaultdict
from datetime import date, datetime, timezone
from html import escape
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile, mkdtemp
from typing import Iterable
from urllib.request import urlopen

from .radars import load_radars
from .scales import linear_colour_scale, log_colour_scale
from .static_artifacts import utc_now

NATURAL_EARTH_10M_COUNTRIES_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/"
    "master/geojson/ne_10m_admin_0_countries.geojson"
)
REQUIRED_SOURCE_FILES = (
    "analysis_summary.json",
    "daily_totals.csv",
    "network_annual_seasonal_totals.csv",
    "phenology.csv",
    "coverage.csv",
)


def _write_compact_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        json.dumps(
            payload,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    )
    with NamedTemporaryFile(
        "w",
        dir=path.parent,
        encoding="utf-8",
        prefix=f".{path.name}.",
        delete=False,
    ) as handle:
        handle.write(content)
        temporary_path = Path(handle.name)
    try:
        temporary_path.chmod(0o644)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _number(value: str | None, *, integer: bool = False) -> int | float | None:
    if value in (None, ""):
        return None
    try:
        return int(float(value)) if integer else round(float(value), 8)
    except ValueError:
        return None


def _daily_record(row: dict[str, str]) -> dict[str, object]:
    return {
        "radar": row["radar"],
        "date": row["date"],
        "pulse": row["pulse"],
        "period": row["solar_period"],
        "season": row["season"],
        "profiles": _number(row.get("profile_count"), integer=True),
        "vid": _number(row.get("vid_birds_per_km2")),
        "mean_vid": _number(row.get("mean_vid_birds_per_km2_per_profile")),
        "height_m": _number(row.get("mean_weighted_height_m")),
        "speed_ms": _number(row.get("mean_ff_ms")),
        **(
            {
                "mixture_" + key: _number(row.get("mixture_" + key), integer=True)
                for key in ("corrected", "retained_uncorrected", "missing")
            }
            if "mixture_corrected" in row
            else {}
        ),
    }


def _annual_record(row: dict[str, str]) -> dict[str, object]:
    return {
        "year": _number(row.get("year"), integer=True),
        "pulse": row["pulse"],
        "period": row["solar_period"],
        "season": row["season"],
        "days": _number(row.get("day_count"), integer=True),
        "radars": _number(row.get("radar_count"), integer=True),
        "profiles": _number(row.get("profile_count"), integer=True),
        "mean_daily_vid": _number(row.get("mean_daily_vid_birds_per_km2")),
        "mean_profile_vid": _number(row.get("mean_profile_vid_birds_per_km2")),
        "vid": _number(row.get("vid_birds_per_km2")),
    }


def _phenology_record(row: dict[str, str]) -> dict[str, object]:
    return {
        "year": _number(row.get("year"), integer=True),
        "radar": row["radar"],
        "pulse": row["pulse"],
        "period": row["solar_period"],
        "season": row["season"],
        "days": _number(row.get("day_count"), integer=True),
        "onset_5": row.get("onset_5_date") or None,
        "early_10": row.get("early_10_date") or None,
        "median_50": row.get("median_50_date") or None,
        "late_90": row.get("late_90_date") or None,
        "peak": row.get("peak_date") or None,
        "peak_vid": _number(row.get("peak_vid_birds_per_km2")),
    }


def _coverage_record(row: dict[str, str]) -> dict[str, object]:
    return {
        "year": _number(row.get("year"), integer=True),
        "radar": row["radar"],
        "pulse": row["pulse"],
        "files": _number(row.get("file_count"), integer=True),
        "profiles": _number(row.get("profile_count"), integer=True),
        "failed": _number(row.get("failed_file_count"), integer=True),
        "first_date": row.get("first_date") or None,
        "last_date": row.get("last_date") or None,
    }


def _load_boundary(source: str | Path) -> dict[str, object]:
    text = str(source)
    if text.startswith(("https://", "http://")):
        with urlopen(text, timeout=90) as response:
            payload = json.loads(response.read().decode("utf-8"))
    else:
        payload = json.loads(Path(source).read_text(encoding="utf-8"))
    if payload.get("type") != "FeatureCollection":
        raise ValueError("boundary source must be a GeoJSON FeatureCollection")
    features = [
        feature
        for feature in payload.get("features", [])
        if feature.get("properties", {}).get("ADM0_A3") in {"GBR", "IRL"}
    ]
    if {feature.get("properties", {}).get("ADM0_A3") for feature in features} != {"GBR", "IRL"}:
        raise ValueError("boundary source does not contain GBR and IRL features")
    return {
        "type": "FeatureCollection",
        "features": features,
        "properties": {
            "bbox": [-12.5, 48.5, 3.5, 61.5],
            "resolution": "Natural Earth 1:10m",
            "source": text,
        },
    }


def write_boundary(
    output: Path, *, boundary_source: str | Path = NATURAL_EARTH_10M_COUNTRIES_URL
) -> dict[str, object]:
    """Write the shared high-resolution UK/Ireland map asset."""

    boundary = _load_boundary(boundary_source)
    _write_compact_json(output, boundary)
    return {
        "ok": True,
        "output": str(output),
        "resolution": str(boundary["properties"]["resolution"]),
        "feature_count": len(boundary["features"]),
    }


def _svg_frame(
    title: str, subtitle: str, body: str, *, width: int = 1200, height: int = 680
) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img">
  <title>{escape(title)}</title>
  <desc>{escape(subtitle)}</desc>
  <rect width="{width}" height="{height}" fill="#ffffff"/>
  <text x="72" y="58" font-family="system-ui,sans-serif" font-size="26" font-weight="700" fill="#17251f">{escape(title)}</text>
  <text x="72" y="86" font-family="system-ui,sans-serif" font-size="14" fill="#66736b">{escape(subtitle)}</text>
  {body}
</svg>
"""


def _scale(value: float, low: float, high: float, start: float, end: float) -> float:
    if high <= low:
        return (start + end) / 2
    return start + ((value - low) / (high - low)) * (end - start)


def _line_plot(
    title: str,
    subtitle: str,
    series: dict[str, list[tuple[int, float]]],
    *,
    y_label: str,
) -> str:
    left, right, top, bottom = 92, 1140, 125, 590
    points = [point for values in series.values() for point in values]
    years = [point[0] for point in points]
    values = [point[1] for point in points]
    x_min, x_max = min(years), max(years)
    y_max = max(values) * 1.08 if values else 1
    colours = ("#1d6b58", "#c94f3d", "#5876a8", "#d39b2b")
    parts = [
        f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#98a59d"/>',
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" stroke="#98a59d"/>',
        f'<text x="24" y="{(top + bottom) / 2}" transform="rotate(-90 24 {(top + bottom) / 2})" '
        f'font-family="system-ui,sans-serif" font-size="13" fill="#56635c">{escape(y_label)}</text>',
    ]
    for tick in range(5):
        value = y_max * tick / 4
        y = _scale(value, 0, y_max, bottom, top)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="#e4e9e5"/>')
        parts.append(
            f'<text x="{left - 12}" y="{y + 5:.1f}" text-anchor="end" '
            f'font-family="system-ui,sans-serif" font-size="12" fill="#66736b">{value:.1f}</text>'
        )
    for year in range(x_min, x_max + 1, 2):
        x = _scale(year, x_min, x_max, left, right)
        parts.append(
            f'<text x="{x:.1f}" y="{bottom + 28}" text-anchor="middle" '
            f'font-family="system-ui,sans-serif" font-size="12" fill="#66736b">{year}</text>'
        )
    for index, (name, rows) in enumerate(series.items()):
        colour = colours[index % len(colours)]
        coords = [
            (_scale(year, x_min, x_max, left, right), _scale(value, 0, y_max, bottom, top))
            for year, value in sorted(rows)
        ]
        path = " ".join(
            f"{'M' if i == 0 else 'L'} {x:.1f} {y:.1f}" for i, (x, y) in enumerate(coords)
        )
        parts.append(f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="3"/>')
        parts.extend(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{colour}"/>' for x, y in coords
        )
        legend_x = 720 + (index % 2) * 200
        legend_y = 104 + (index // 2) * 22
        parts.append(
            f'<line x1="{legend_x}" y1="{legend_y}" x2="{legend_x + 26}" y2="{legend_y}" stroke="{colour}" stroke-width="3"/>'
        )
        parts.append(
            f'<text x="{legend_x + 34}" y="{legend_y + 5}" font-family="system-ui,sans-serif" '
            f'font-size="13" fill="#344139">{escape(name)}</text>'
        )
    return _svg_frame(title, subtitle, "".join(parts))


def _bar_plot(title: str, subtitle: str, values: list[tuple[str, float]]) -> str:
    left, right, top, bottom = 92, 1140, 125, 590
    maximum = max(value for _, value in values) * 1.08 if values else 1
    gap = 18
    width = (right - left - gap * (len(values) - 1)) / max(1, len(values))
    colours = ("#1d6b58", "#d39b2b", "#c94f3d")
    parts = [f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#98a59d"/>']
    for index, (label, value) in enumerate(values):
        x = left + index * (width + gap)
        y = _scale(value, 0, maximum, bottom, top)
        colour = colours[index % 3]
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{bottom - y:.1f}" fill="{colour}"/>'
        )
        parts.append(
            f'<text x="{x + width / 2:.1f}" y="{bottom + 25}" text-anchor="middle" '
            f'font-family="system-ui,sans-serif" font-size="12" fill="#56635c">{escape(label)}</text>'
        )
        parts.append(
            f'<text x="{x + width / 2:.1f}" y="{y - 10:.1f}" text-anchor="middle" '
            f'font-family="system-ui,sans-serif" font-size="12" font-weight="700" fill="#344139">{value:.1f}</text>'
        )
    return _svg_frame(title, subtitle, "".join(parts))


def _coverage_plot(rows: list[dict[str, object]], pulse: str) -> str:
    filtered = [row for row in rows if row["pulse"] == pulse]
    radars = sorted({str(row["radar"]) for row in filtered})
    years = sorted({int(row["year"]) for row in filtered if row["year"] is not None})
    left, right, top, bottom = 220, 1140, 122, 610
    row_height = (bottom - top) / max(1, len(radars))
    parts = []
    for year in years:
        x = _scale(year, min(years), max(years), left, right)
        parts.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{bottom}" stroke="#e4e9e5"/>')
        parts.append(
            f'<text x="{x:.1f}" y="{bottom + 24}" text-anchor="middle" '
            f'font-family="system-ui,sans-serif" font-size="11" fill="#66736b">{year}</text>'
        )
    available = {
        (str(row["radar"]), int(row["year"])) for row in filtered if row["year"] is not None
    }
    for index, radar in enumerate(radars):
        y = top + (index + 0.5) * row_height
        parts.append(
            f'<text x="{left - 12}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-family="system-ui,sans-serif" font-size="11" fill="#344139">{escape(radar.replace("-", " ").title())}</text>'
        )
        for year in years:
            if (radar, year) in available:
                x = _scale(year, min(years), max(years), left, right)
                parts.append(
                    f'<rect x="{x - 11:.1f}" y="{y - 7:.1f}" width="22" height="14" fill="#1d6b58"/>'
                )
    return _svg_frame(
        "Radar archive coverage",
        f"Years with {pulse.upper()} VPTS data; availability is not equal sampling effort",
        "".join(parts),
    )


def _make_plots(
    output_dir: Path,
    annual: list[dict[str, object]],
    phenology: list[dict[str, object]],
    coverage: list[dict[str, object]],
    *,
    asset_prefix: Path,
    pulse: str = "lp",
    trend_end_year: int = 2025,
) -> list[str]:
    plots_dir = output_dir / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)
    nocturnal: dict[str, list[tuple[int, float]]] = {"Spring night": [], "Autumn night": []}
    for row in annual:
        if (
            row["pulse"] == pulse
            and row["period"] == "night"
            and row["season"] in {"spring", "autumn"}
            and isinstance(row["year"], int)
            and row["year"] <= trend_end_year
            and isinstance(row["mean_daily_vid"], (int, float))
        ):
            nocturnal[f"{str(row['season']).title()} night"].append(
                (row["year"], float(row["mean_daily_vid"]))
            )
    annual_svg = _line_plot(
        "Annual nocturnal bird passage",
        f"Network mean daily VID passage index, {pulse.upper()} only; partial 2026 excluded",
        nocturnal,
        y_label="Mean daily VID (birds km-2 per radar-day)",
    )

    period_values: list[tuple[str, float]] = []
    for period in ("day", "civil_twilight", "night"):
        values = [
            float(row["mean_daily_vid"])
            for row in annual
            if row["pulse"] == pulse
            and row["period"] == period
            and isinstance(row["year"], int)
            and row["year"] <= trend_end_year
            and isinstance(row["mean_daily_vid"], (int, float))
        ]
        period_values.append(
            (period.replace("_", " ").title(), sum(values) / len(values) if values else 0)
        )
    activity_svg = _bar_plot(
        "Bird passage by solar period",
        f"Mean of annual-season network mean daily VID, {pulse.upper()} only, 2013-{trend_end_year}",
        period_values,
    )

    phenology_series: dict[str, list[tuple[int, float]]] = {
        "Spring median": [],
        "Autumn median": [],
    }
    grouped: dict[tuple[int, str], list[int]] = defaultdict(list)
    for row in phenology:
        if (
            row["pulse"] == pulse
            and row["period"] == "night"
            and row["season"] in {"spring", "autumn"}
            and isinstance(row["year"], int)
            and row["year"] <= trend_end_year
            and isinstance(row["median_50"], str)
        ):
            grouped[(row["year"], str(row["season"]))].append(
                date.fromisoformat(row["median_50"]).timetuple().tm_yday
            )
    for (year, season), values in grouped.items():
        phenology_series[f"{season.title()} median"].append((year, float(median(values))))
    phenology_svg = _line_plot(
        "Nocturnal migration phenology",
        f"Median passage date across radars, {pulse.upper()} only",
        phenology_series,
        y_label="Day of year",
    )

    assets = {
        "annual_nocturnal_lp.svg": annual_svg,
        "solar_period_lp.svg": activity_svg,
        "phenology_night_lp.svg": phenology_svg,
        "coverage_lp.svg": _coverage_plot(coverage, pulse),
    }
    for name, content in assets.items():
        path = plots_dir / name
        path.write_text(content, encoding="ascii")
        path.chmod(0o644)
    return [(asset_prefix / "plots" / name).as_posix() for name in assets]


def _radar_payload(radars_path: Path) -> list[dict[str, object]]:
    return [
        {
            "slug": radar.slug,
            "label": radar.label,
            "latitude": radar.latitude,
            "longitude": radar.longitude,
            "height_m": radar.height_m,
        }
        for radar in load_radars(radars_path)
        if radar.latitude is not None and radar.longitude is not None
    ]


def _historical_release_id(
    analysis: dict[str, object],
    *,
    source_dir: Path,
    radars_path: Path,
    boundary: dict[str, object],
) -> str:
    """Return a stable release identifier for one immutable input package."""

    finished_at = str(analysis.get("finished_at") or "")
    try:
        finished = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("analysis_summary.json requires a valid finished_at timestamp") from exc
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=timezone.utc)
    stamp = finished.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    digest = hashlib.sha256()
    digest.update(b"birdcast-uk-historical-1.2\0")
    for name in REQUIRED_SOURCE_FILES:
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update((source_dir / name).read_bytes())
        digest.update(b"\0")
    digest.update(radars_path.read_bytes())
    digest.update(b"\0")
    digest.update(
        json.dumps(boundary, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    )
    return f"{stamp}-{digest.hexdigest()[:12]}"


def _validate_historical_inputs(
    analysis: dict[str, object],
    *,
    daily_rows: list[dict[str, str]],
    annual_rows: list[dict[str, str]],
    phenology_rows: list[dict[str, str]],
    coverage_rows: list[dict[str, str]],
    radar_slugs: set[str],
) -> None:
    """Reject incomplete analysis packages before writing public artifacts."""

    if analysis.get("failure_count") != 0:
        raise ValueError("historical analysis must report failure_count=0")
    for name, rows in (
        ("daily_totals.csv", daily_rows),
        ("network_annual_seasonal_totals.csv", annual_rows),
        ("phenology.csv", phenology_rows),
        ("coverage.csv", coverage_rows),
    ):
        if not rows:
            raise ValueError(f"historical source contains no data rows: {name}")
    daily_radars = {str(row.get("radar") or "").strip() for row in daily_rows}
    if daily_radars != radar_slugs:
        missing = sorted(radar_slugs - daily_radars)
        unexpected = sorted(daily_radars - radar_slugs)
        raise ValueError(
            "daily historical radar coverage does not match configured radars "
            f"(missing={missing}, unexpected={unexpected})"
        )
    for row in daily_rows:
        try:
            parsed = date.fromisoformat(str(row.get("date") or ""))
            year = int(str(row.get("year") or ""))
        except ValueError as exc:
            raise ValueError("daily historical rows require valid date and year fields") from exc
        if parsed.year != year:
            raise ValueError("daily historical row year does not match its date")
        if row.get("pulse") not in {"lp", "sp"}:
            raise ValueError("daily historical rows require lp or sp pulse labels")


def _validate_historical_release(
    release_dir: Path,
    manifest: dict[str, object],
    *,
    output_root: Path,
) -> None:
    """Check that the staged manifest is complete and self-contained."""

    assets = manifest.get("assets")
    if not isinstance(assets, dict):
        raise ValueError("historical manifest requires an assets object")

    def references(value: object) -> Iterable[str]:
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for nested in value.values():
                yield from references(nested)
        elif isinstance(value, list):
            for nested in value:
                yield from references(nested)

    expected_prefix = release_dir.relative_to(output_root).as_posix() + "/"
    paths = list(references(assets))
    if not paths or any(not path.startswith(expected_prefix) for path in paths):
        raise ValueError("historical assets must stay inside their immutable release")
    for relative in paths:
        path = output_root / relative
        if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
            raise ValueError(f"historical release asset is missing or empty: {relative}")


def build_historical_products(
    source_dir: Path,
    output_root: Path,
    *,
    radars_path: Path,
    boundary_source: str | Path = NATURAL_EARTH_10M_COUNTRIES_URL,
    expected_latest_date: str | None = None,
    dataset_id: str = "original",
    detail_receipts: Path | None = None,
    colour_scales: dict | None = None,
    reuse_details: dict | None = None,
) -> dict[str, object]:
    if dataset_id not in {"original", "mixture-default"}:
        raise ValueError("unsupported observation dataset")
    product = "historical-mixture" if dataset_id == "mixture-default" else "historical"
    if dataset_id == "mixture-default" and detail_receipts is None:
        raise ValueError("mixture publication requires verified detail receipts")
    missing = [name for name in REQUIRED_SOURCE_FILES if not (source_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(f"historical source is missing: {', '.join(missing)}")

    analysis = json.loads((source_dir / "analysis_summary.json").read_text(encoding="utf-8"))
    if not isinstance(analysis, dict):
        raise ValueError("analysis_summary.json must contain a JSON object")
    daily_source_rows = _read_csv(source_dir / "daily_totals.csv")
    annual_source_rows = _read_csv(source_dir / "network_annual_seasonal_totals.csv")
    phenology_source_rows = _read_csv(source_dir / "phenology.csv")
    coverage_source_rows = _read_csv(source_dir / "coverage.csv")
    radars = _radar_payload(radars_path)
    radar_slugs = {str(radar["slug"]) for radar in radars}
    if not radar_slugs:
        raise ValueError("radar metadata contains no geolocated radars")
    _validate_historical_inputs(
        analysis,
        daily_rows=daily_source_rows,
        annual_rows=annual_source_rows,
        phenology_rows=phenology_source_rows,
        coverage_rows=coverage_source_rows,
        radar_slugs=radar_slugs,
    )
    source_latest_date = max(str(row["date"]) for row in daily_source_rows)
    if expected_latest_date is not None:
        date.fromisoformat(expected_latest_date)
        if source_latest_date != expected_latest_date:
            raise ValueError(
                "historical source latest date does not match the release contract "
                f"(expected={expected_latest_date}, actual={source_latest_date})"
            )
    boundary = _load_boundary(boundary_source)
    release_id = _historical_release_id(
        analysis,
        source_dir=source_dir,
        radars_path=radars_path,
        boundary=boundary,
    )
    archive_root = output_root / "archive" / product
    archive_root.mkdir(parents=True, exist_ok=True)
    release_dir = archive_root / release_id
    if release_dir.exists():
        manifest_path = release_dir / "manifest.json"
        if not manifest_path.is_file():
            raise FileExistsError(
                f"historical release path exists without a manifest: {release_dir}"
            )
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(existing, dict) or existing.get("release_id") != release_id:
            raise ValueError(f"existing historical release identity is invalid: {release_dir}")
        _validate_historical_release(release_dir, existing, output_root=output_root)
        _write_compact_json(output_root / "latest" / f"{product}.json", existing)
        existing_assets = existing.get("assets", {})
        plots = existing_assets.get("plots", []) if isinstance(existing_assets, dict) else []
        return {
            "ok": True,
            "reused": True,
            "generated_at_utc": existing.get("generated_at_utc"),
            "release_id": release_id,
            "first_date": existing.get("first_date"),
            "latest_date": existing.get("latest_date"),
            "year_count": len(existing.get("years", [])),
            "daily_row_count": len(daily_source_rows),
            "radar_count": len(radars),
            "plot_count": len(plots) if isinstance(plots, list) else 0,
            "output_root": str(output_root),
        }
    staging_dir = Path(mkdtemp(prefix=f".{release_id}.", dir=archive_root))
    asset_prefix = Path("archive") / product / release_id
    daily_dir = staging_dir / "daily"
    daily_dir.mkdir(parents=True)

    try:
        daily_by_year: dict[int, list[dict[str, object]]] = defaultdict(list)
        min_date: str | None = None
        max_date: str | None = None
        for row in daily_source_rows:
            record = _daily_record(row)
            year = int(row["year"])
            daily_by_year[year].append(record)
            min_date = record["date"] if min_date is None or record["date"] < min_date else min_date
            max_date = record["date"] if max_date is None or record["date"] > max_date else max_date

        daily_assets: dict[str, str] = {}
        for year, rows in sorted(daily_by_year.items()):
            path = daily_dir / f"{year}.json"
            _write_compact_json(path, {"year": year, "rows": rows})
            daily_assets[str(year)] = (asset_prefix / "daily" / f"{year}.json").as_posix()

        annual = [_annual_record(row) for row in annual_source_rows]
        phenology = [_phenology_record(row) for row in phenology_source_rows]
        coverage = [_coverage_record(row) for row in coverage_source_rows]

        _write_compact_json(staging_dir / "annual.json", {"rows": annual})
        _write_compact_json(staging_dir / "phenology.json", {"rows": phenology})
        _write_compact_json(staging_dir / "coverage.json", {"rows": coverage})
        _write_compact_json(staging_dir / "uk_boundary.geojson", boundary)
        plot_assets = _make_plots(
            staging_dir,
            annual,
            phenology,
            coverage,
            asset_prefix=asset_prefix,
            trend_end_year=int(analysis.get("trend_end_year", 2025)),
        )

        radar_dates: dict[str, list[str]] = defaultdict(list)
        for rows in daily_by_year.values():
            for row in rows:
                radar_dates[str(row["radar"])].append(str(row["date"]))
        radar_coverage = [
            {
                "radar": radar["slug"],
                "first_date": min(radar_dates[str(radar["slug"])]),
                "last_date": max(radar_dates[str(radar["slug"])]),
            }
            for radar in radars
        ]
        generated_at = utc_now()
        manifest = {
            "schema_version": "live-uk-bird-maps-historical-1.2",
            "release_id": release_id,
            "data_available": True,
            "generated_at_utc": generated_at,
            "first_date": min_date,
            "latest_date": max_date,
            "years": sorted(daily_by_year),
            "default_pulse": "lp",
            "pulse_products": ["lp", "sp"],
            "solar_periods": ["night", "civil_twilight", "day"],
            "metric": {
                "id": "vid",
                "label": "Vertical integrated density passage index",
                "units": "birds km-2",
                "altitude_min_m": analysis.get("alt_min_m"),
                "altitude_max_m": analysis.get("alt_max_m"),
                "interpretation": (
                    "VID integrated over altitude is a passage index. It is not an absolute bird count "
                    "or a population estimate."
                ),
            },
            "source": {
                "dataset": "bioRad VPTS current_ci_le4",
                "files_seen": analysis.get("files_seen"),
                "profiles_seen": analysis.get("profiles_seen"),
                "rows_seen": analysis.get("rows_seen"),
                "failure_count": analysis.get("failure_count"),
                "finished_at_utc": analysis.get("finished_at"),
                "complete_local_date_through": analysis.get("complete_local_date_through"),
                "input_snapshot_sha256": analysis.get("input_snapshot_sha256"),
                "catch_up_missing_source_days": analysis.get("catch_up_missing_source_days", []),
            },
            "radars": radars,
            "radar_coverage": radar_coverage,
            "colour_scales": {
                "vid": log_colour_scale(
                    (
                        float(row["vid"])
                        for rows in daily_by_year.values()
                        for row in rows
                        if row.get("vid") is not None
                    ),
                    units="birds km-2",
                ),
                "height_m": linear_colour_scale(
                    (
                        float(row["height_m"])
                        for rows in daily_by_year.values()
                        for row in rows
                        if row.get("height_m") is not None
                    ),
                    units="m",
                ),
                "speed_ms": linear_colour_scale(
                    (
                        float(row["speed_ms"])
                        for rows in daily_by_year.values()
                        for row in rows
                        if row.get("speed_ms") is not None
                    ),
                    units="m s-1",
                ),
            },
            "assets": {
                "daily_by_year": daily_assets,
                "annual": (asset_prefix / "annual.json").as_posix(),
                "phenology": (asset_prefix / "phenology.json").as_posix(),
                "coverage": (asset_prefix / "coverage.json").as_posix(),
                "boundary": (asset_prefix / "uk_boundary.geojson").as_posix(),
                "plots": plot_assets,
                "release_manifest": (asset_prefix / "manifest.json").as_posix(),
            },
        }
        if dataset_id == "mixture-default":
            from .mixture_publication import stage_details

            manifest.update(
                dataset_id=dataset_id,
                processing=analysis,
                label="Mixture-cleaned — bioRad defaults",
            )
            manifest["source"]["dataset"] = "bioRad default mixture 5–35 km"
            manifest["assets"]["detail_indexes"] = stage_details(
                detail_receipts,
                staging_dir,
                asset_prefix,
                reuse=reuse_details,
                output_root=output_root,
            )
            manifest["detail_url_template"] = (
                asset_prefix.as_posix() + "/details/{radar}/{yyyy}/{yyyymmdd}_{pulse}.json"
            )
            if colour_scales is None:
                raise ValueError("mixture comparison requires original colour scales")
            manifest["colour_scales"] = colour_scales
        _write_compact_json(staging_dir / "manifest.json", manifest)
        os.replace(staging_dir, release_dir)
        _validate_historical_release(release_dir, manifest, output_root=output_root)
        _write_compact_json(output_root / "latest" / f"{product}.json", manifest)
        return {
            "ok": True,
            "generated_at_utc": generated_at,
            "release_id": release_id,
            "first_date": min_date,
            "latest_date": max_date,
            "year_count": len(daily_by_year),
            "daily_row_count": sum(len(rows) for rows in daily_by_year.values()),
            "radar_count": len(radars),
            "plot_count": len(plot_assets),
            "output_root": str(output_root),
        }
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)
