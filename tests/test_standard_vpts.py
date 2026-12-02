from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from birdcast_uk.observed import (
    _calculated_solar_times,
    _hourly_rows,
    _night_metrics,
    _profiles_from_rows,
)


def _profiles(rows):
    return _profiles_from_rows(rows, altitude_min_m=200, altitude_max_m=4000)


def _row(**values):
    return {
        "radar": "munduff-hill",
        "pulse": "sp",
        "datetime": "2026-06-21T22:00:00Z",
        "height": 200,
        "dens": 10,
        "ff": 10,
        "dd": 90,
        "gap": False,
        "dbz": -20,
        "dbz_all": -10,
        "radar_latitude": 56.21472,
        "radar_longitude": -3.31167,
        **values,
    }


def _references():
    # Produced by bioRad 0.12.0 sunrise()/sunset() on sci2, 2026-11-04.
    # Default elevation=-0.268; UTC; see docs/standard-vpts.md for command.
    with (Path(__file__).parent / "fixtures/biorad_solar_reference.csv").open() as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("reference", _references(), ids=lambda r: f"{r['radar']}-{r['date']}")
def test_solar_calculation_matches_biorad_definition(reference):
    expected = [
        datetime.fromisoformat(reference[name].replace("Z", "+00:00"))
        for name in ("sunrise", "sunset")
    ]
    actual = _calculated_solar_times(
        expected[0].date(), float(reference["radar_latitude"]), float(reference["radar_longitude"])
    )
    for observed, baseline in zip(actual, expected):
        assert abs((observed - baseline).total_seconds()) < 1


@pytest.mark.parametrize("radar", ["munduff-hill", "jersey"])
@pytest.mark.parametrize("season_date", ["2026-03-20", "2026-06-21", "2026-09-22", "2026-12-21"])
def test_canonical_profiles_preserve_seasonal_nights_and_coverage(radar, season_date):
    first = datetime.fromisoformat(season_date).replace(tzinfo=timezone.utc)
    references = {r["date"]: r for r in _references() if r["radar"] == radar}
    legacy = []
    canonical = []
    # Two full dates at the radar's five-minute cadence include both sides of
    # the intervening sunset-to-sunrise night and summer/winter daylight.
    for step in range(2 * 24 * 12):
        timestamp = first + timedelta(minutes=5 * step)
        reference = references[timestamp.date().isoformat()]
        sunrise = datetime.fromisoformat(reference["sunrise"].replace("Z", "+00:00"))
        sunset = datetime.fromisoformat(reference["sunset"].replace("Z", "+00:00"))
        row = _row(
            radar=radar,
            datetime=timestamp.isoformat(),
            radar_latitude=reference["radar_latitude"],
            radar_longitude=reference["radar_longitude"],
        )
        canonical.append(row)
        old = {key: value for key, value in row.items() if key != "dbz_all"}
        old.update(
            DBZH=row["dbz_all"],
            day=sunrise < timestamp < sunset,
            sunrise=reference["sunrise"],
            sunset=reference["sunset"],
        )
        legacy.append(old)

    old_profiles, new_profiles = _profiles(legacy), _profiles(canonical)
    fields = ("is_day", "night_date", "mtr_birds_km_h", "vid_birds_per_km2", "rain_suspect")
    assert [[p[k] for k in fields] for p in new_profiles] == [
        [p[k] for k in fields] for p in old_profiles
    ]
    # All-hour model inputs must remain exactly the same.
    assert _hourly_rows(new_profiles, include_phenology=False) == _hourly_rows(
        old_profiles, include_phenology=False
    )
    night_date = first.strftime("%Y%m%d")
    metrics = []
    for profiles in (old_profiles, new_profiles):
        night = [p for p in profiles if p["night_date"] == night_date]
        metrics.append(
            _night_metrics(radar, night_date, night, None, max_integration_gap_minutes=20)
        )
    old, new = metrics
    for key in (
        "profile_count",
        "integrated_interval_count",
        "integrated_hours",
        "migration_traffic_birds_per_km",
        "mean_mtr_birds_km_h",
        "quality_class",
    ):
        assert new[key] == old[key]
    assert new["expected_night_hours"] == pytest.approx(old["expected_night_hours"], abs=2 / 3600)
    assert new["coverage_fraction"] == pytest.approx(old["coverage_fraction"], abs=0.0001)


@pytest.mark.parametrize(
    "all_reflectivity,biological_reflectivity,rain", [(20, -20, True), (-20, 20, False)]
)
def test_rain_qc_uses_all_scatterer_reflectivity(all_reflectivity, biological_reflectivity, rain):
    canonical = [
        _row(height=h, dbz_all=all_reflectivity, dbz=biological_reflectivity)
        for h in (200, 400, 600, 800, 1000)
    ]
    legacy = []
    for row in canonical:
        old = {key: value for key, value in row.items() if key != "dbz_all"}
        old["DBZH"] = all_reflectivity
        legacy.append(old)
    for rows in (canonical, legacy):
        profile = _profiles(rows)[0]
        assert profile["rain_suspect"] is rain
        assert profile["rain_layer_fraction"] == int(rain)
        assert profile["mtr_birds_km_h"] == (None if rain else 360)


def test_biological_reflectivity_is_not_a_rain_fallback():
    rows = [_row(height=h, dbz=20) for h in (200, 400, 600, 800, 1000)]
    for row in rows:
        del row["dbz_all"]
    assert _profiles(rows)[0]["rain_suspect"] is False


@pytest.mark.parametrize(
    "coordinates",
    [
        {"radar_latitude": None},
        {"radar_longitude": "NaN"},
        {"radar_latitude": 91},
        {"radar_longitude": -181},
    ],
)
@pytest.mark.parametrize("density", [10, "NaN"])
def test_canonical_missing_solar_metadata_requires_valid_coordinates(coordinates, density):
    with pytest.raises(ValueError, match="require valid radar_latitude and radar_longitude"):
        _profiles([_row(dens=density, **coordinates)])


def test_explicit_solar_metadata_and_day_are_preserved():
    profile = _profiles(
        [
            _row(
                radar_latitude=None,
                radar_longitude=None,
                sunrise="2026-06-21T04:00:00Z",
                sunset="2026-06-21T23:00:00Z",
                day=False,
            )
        ]
    )[0]
    assert profile["sunrise_utc"] == "2026-06-21T04:00:00Z"
    assert profile["sunset_utc"] == "2026-06-21T23:00:00Z"
    assert profile["is_day"] is False


def test_partial_solar_metadata_only_fills_missing_value():
    profile = _profiles([_row(sunrise="2026-06-21T04:00:00Z", day=False)])[0]
    assert profile["sunrise_utc"] == "2026-06-21T04:00:00Z"
    assert profile["sunset_utc"].startswith("2026-06-21T20:59:")
    assert profile["is_day"] is False


def test_canonical_polar_day_has_an_actionable_error():
    with pytest.raises(ValueError, match="cannot calculate standard VPTS sunrise/sunset"):
        _profiles([_row(radar_latitude=89)])
