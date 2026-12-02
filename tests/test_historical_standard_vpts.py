import csv
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from birdcast_uk.historical_statistics import add_profile_to_daily


def _references():
    with (Path(__file__).parent / "fixtures/biorad_solar_reference.csv").open() as handle:
        return list(csv.DictReader(handle))


def _accumulate(reference, timestamp, rows):
    daily = {}
    add_profile_to_daily(
        daily,
        reference["radar"],
        "sp",
        timestamp,
        float(reference["radar_latitude"]),
        float(reference["radar_longitude"]),
        timestamp.strftime("%Y%m%d"),
        rows,
        "dens",
        200,
        4000,
        False,
    )
    return daily


@pytest.mark.parametrize("reference", _references(), ids=lambda r: f"{r['radar']}-{r['date']}")
def test_historical_standard_profiles_preserve_daylight_diagnostic(reference):
    sunrise = datetime.fromisoformat(reference["sunrise"].removesuffix("Z"))
    sunset = datetime.fromisoformat(reference["sunset"].removesuffix("Z"))
    first = datetime.fromisoformat(reference["date"])
    for step in range(48):
        timestamp = first + timedelta(minutes=30 * step)
        old = {
            "height": 200,
            "dens": 10,
            "eta": 20,
            "ff": 5,
            "gap": False,
            "day": sunrise < timestamp < sunset,
        }
        new = {key: value for key, value in old.items() if key != "day"}
        new["dbz_all"] = -20
        assert _accumulate(reference, timestamp, [new]) == _accumulate(reference, timestamp, [old])


def test_historical_explicit_day_retains_precedence_over_calculation():
    reference = _references()[0]
    timestamp = datetime.fromisoformat(reference["date"] + "T12:00:00")
    rows = [{"height": height, "dens": 10, "dbz_all": -20} for height in (200, 400)]
    rows[1]["day"] = False
    daily = _accumulate(reference, timestamp, rows)
    assert next(iter(daily.values()))["bio_day_profile_count"] == 0


def test_historical_missing_density_does_not_create_daylight_observations():
    reference = _references()[0]
    timestamp = datetime.fromisoformat(reference["date"] + "T12:00:00")
    old = {"height": 200, "dens": "NA", "day": True}
    new = {"height": 200, "dens": "NaN", "dbz_all": ""}
    assert _accumulate(reference, timestamp, [new]) == _accumulate(reference, timestamp, [old])
