"""Offline fixtures for the Pollenrapporten station archive."""

import gzip
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import station_pollen as pollen

STOCKHOLM = "2a2a2a2a-2a2a-4a2a-aa2a-2a2a2a303a32"
NO_RECORDS = "2a2a2a2a-2a2a-4a2a-aa2a-2a2a2a303a33"
NATIONAL = "2a2a2a2a-2a2a-4a2a-aa2a-2a2a2a303a34"
BIRCH = "2a2a2a2a-2a2a-4a2a-aa2a-2a313a32333a"
NOW = datetime(2026, 4, 17, tzinfo=timezone.utc)


def observation(day, count, technical_error=False):
    return {"date": f"{day}T00:00:00", "regionId": STOCKHOLM, "pollenId": BIRCH,
            "dailyCount": count, "technicalError": technical_error}


class Fixture:
    def __init__(self, rows=(), broken_at=None):
        self.rows = rows
        self.broken_at = broken_at
        self.windows = []

    def __call__(self, endpoint, query):
        if endpoint == "regions":
            rows = [
                {"id": STOCKHOLM, "name": "Stockholm", "latitude": "59.365610", "longitude": "18.059640"},
                {"id": NO_RECORDS, "name": "Ljusdal", "latitude": "61.826207", "longitude": "16.104151"},
                {"id": NATIONAL, "name": "Sverige", "latitude": None, "longitude": None},
            ]
        elif endpoint == "pollen-types":
            rows = [{"id": BIRCH, "name": "Björk", "hasPollenCounts": True,
                     "thresholdLow": 10, "thresholdMedium": 100, "thresholdHigh": 1000,
                     "thresholdVeryHigh": 15000}]
        elif endpoint == "pollen-level-definitions":
            rows = [{"level": 1, "name": "Låga"}]
        else:
            start, end = query["start_date"], query["end_date"]
            if query["offset"] == 0:
                self.windows.append((start, end))
            rows = [r for r in self.rows if start.isoformat() <= r["date"][:10] <= end.isoformat()]
        offset = query["offset"]
        items = rows[offset:offset + min(2, query["limit"])]
        if endpoint == "pollen-count" and offset == self.broken_at:
            items = []
        return {"_meta": {"totalRecords": len(rows), "offset": offset, "count": len(items)},
                "items": list(items)}


class StationArchiveTest(unittest.TestCase):
    def test_daily_reruns_corrections_and_static_files(self):
        rows = [observation("2026-04-12", 3), observation("2026-04-14", 0),
                observation("2026-04-15", 10, True), observation("2026-04-16", None)]
        initial = pollen.refresh(pollen.empty_archive(), Fixture(rows), NOW)
        daily = Fixture([observation("2026-04-12", 5), *rows[1:3], observation("2026-04-17", 2)])
        rerun = pollen.refresh(initial, daily, NOW)
        again = pollen.refresh(rerun, daily, NOW)
        self.assertEqual(rerun, again)
        self.assertEqual(daily.windows[0], (date(2026, 3, 28), date(2026, 4, 17)))
        self.assertEqual(initial["years"]["2026"]["data"][STOCKHOLM][BIRCH]["2026-04-12"], 3)
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            pollen.publish(rerun, folder)
            index = json.loads((folder / "metadata.json").read_text())
            self.assertEqual(index["stations"][STOCKHOLM]["latitude"], 59.36561)
            self.assertIn(NO_RECORDS, index["stations"])
            self.assertNotIn(NATIONAL, index["stations"])
            self.assertEqual(index["taxa"][BIRCH]["upperBounds"], [10, 100, 1000, 15000])
            self.assertEqual(index["pollenLevels"], {"1": "Låga"})
            self.assertNotIn(NO_RECORDS, index["years"]["2026"]["stationsWithData"])
            series = json.loads((folder / "2026" / STOCKHOLM / "pollen.json").read_text())
            self.assertEqual(series["series"][BIRCH], [[101, 5], [103, 0], [106, 2]])

    def test_partial_refresh_retains_earlier_values(self):
        rows = [observation("2026-04-12", 3), observation("2026-04-13", 8)]
        initial = pollen.refresh(pollen.empty_archive(), Fixture(rows), NOW)
        partial = Fixture([observation("2026-04-13", None, True), observation("2026-04-14", 0)])
        data = pollen.refresh(initial, partial, NOW)["years"]["2026"]["data"][STOCKHOLM][BIRCH]
        self.assertEqual(data, {"2026-04-12": 3, "2026-04-13": 8, "2026-04-14": 0})

    def test_pagination_failure_leaves_snapshot_untouched(self):
        rows = [observation("2026-04-12", 3), observation("2026-04-13", 8), observation("2026-04-14", 1)]
        initial = pollen.refresh(pollen.empty_archive(), Fixture(rows), NOW)
        with tempfile.TemporaryDirectory() as work:
            archive = Path(work) / "archive.gz"
            archive.write_bytes(gzip.compress(json.dumps(initial).encode()))
            before = archive.read_bytes()
            destination = Path(work) / "stations"
            with patch.object(pollen, "request", Fixture(rows, broken_at=2)), \
                 patch.object(pollen, "windows", return_value=[(date(2026, 1, 1), NOW.date())]), \
                 patch("sys.argv", ["station_pollen.py", "--archive", str(archive), "--site", str(destination)]):
                self.assertEqual(pollen.main(), 1)
            self.assertEqual(archive.read_bytes(), before)
            self.assertFalse(destination.exists())
            with patch("sys.argv", ["station_pollen.py", "--publish-only", "--archive", str(archive),
                                    "--site", str(destination)]):
                self.assertEqual(pollen.main(), 0)
            self.assertTrue((destination / "metadata.json").exists())

    def test_duplicate_and_conflicting_rows(self):
        raw = observation("2026-04-15", 21)
        deduplicated = pollen.refresh(pollen.empty_archive(), Fixture([raw, raw]), NOW)
        self.assertEqual(deduplicated["years"]["2026"]["data"][STOCKHOLM][BIRCH], {"2026-04-15": 21})
        with self.assertRaisesRegex(pollen.SourceError, "Conflicting observations"):
            pollen.refresh(pollen.empty_archive(), Fixture([raw, {**raw, "dailyCount": 22}]), NOW)

    def test_year_rollover_and_manual_backfill(self):
        past = datetime(2026, 12, 31, 20, tzinfo=timezone.utc)
        now = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)  # Jan 1 in Stockholm.
        rows = [observation("2026-12-31", 1), observation("2027-01-01", 0)]
        initial = pollen.refresh(pollen.empty_archive(), Fixture(rows), past)
        new_year = Fixture(rows)
        updated = pollen.refresh(initial, new_year, now)
        self.assertEqual(new_year.windows, [(date(2027, 1, 1), date(2027, 1, 1))])
        self.assertEqual(updated["years"]["2026"], initial["years"]["2026"])
        self.assertEqual(updated["years"]["2027"]["data"][STOCKHOLM][BIRCH]["2027-01-01"], 0)
        backfill = Fixture([observation("2024-02-29", 7)])
        updated = pollen.refresh(updated, backfill, now, historical=2024)
        self.assertEqual(backfill.windows, [(date(2024, 1, 1), date(2024, 12, 31))])
        self.assertEqual(set(updated["years"]), {"2024", "2026", "2027"})

    def test_bounded_retries(self):
        with patch.object(pollen, "urlopen", side_effect=pollen.URLError("offline")) as load, \
             patch.object(pollen.time, "sleep") as sleep:
            with self.assertRaisesRegex(pollen.SourceError, "offline"):
                pollen.request("regions", {})
        self.assertEqual(load.call_count, 3)
        self.assertEqual(sleep.call_count, 2)


if __name__ == "__main__":
    unittest.main()
