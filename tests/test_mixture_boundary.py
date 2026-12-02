import pytest

from birdcast_uk.historical_statistics import empty_accumulator
from birdcast_uk.mixture_archive import assemble, sha256, write


def test_automatic_boundary_requires_both_pulses_and_adjacent_utc_files(tmp_path):
    inputs = tmp_path / "inputs.json"
    groups = [{"radar": radar, "year": 2026, "files": [{}] * 6} for radar in ("one", "two")]
    write(inputs, {"groups": groups})
    build = tmp_path / "build"
    for index, group in enumerate(groups):
        daily, receipts = [], []
        for pulse in ("lp", "sp"):
            for stamp in ("20261119", "20261120", "20261121"):
                day = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
                accumulator = empty_accumulator()
                accumulator.update(
                    profile_count=1, row_count_used=1, row_count=1, source_dates=[stamp]
                )
                daily.append([[group["radar"], 2026, "autumn", "night", day, pulse], accumulator])
                receipts.append(
                    {
                        "radar": group["radar"],
                        "pulse": pulse,
                        "date": stamp,
                        "rows": 1,
                        "profiles": 1,
                    }
                )
        root = build / "groups" / f"{index:03d}"
        write(root / "daily.json", daily)
        write(root / "receipts.json", receipts)
        write(root / "result.json", {"files": 6, "manifest_sha256": sha256(inputs)})
    summary = assemble(inputs, build)
    assert summary["complete_local_date_through"] == "2026-11-20"
    assert summary["files_seen"] == 12
    # A missing next-UTC-day SP file from one radar prevents an all-radar boundary.
    receipts[-1]["date"] = "20261122"
    write(build / "groups/001/receipts.json", receipts)
    with pytest.raises(ValueError, match="no complete all-radar"):
        assemble(inputs, build)
