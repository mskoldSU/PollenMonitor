"""Synthetic regression tests for seven-day grid history and size eviction."""
from datetime import date, datetime, time, timedelta, timezone
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import point_history as history


GRID = dict(nx=1, ny=1, x0=0.0, y0=0.0, dx=1.0, dy=1.0, projection={"pole": 90})
RUN_DAY = date(2027, 1, 1)


def manifest(region, run_day, *, tiles=False, tile_value=1, tile_root=None):
    stamps = [datetime.combine(run_day, time(1), timezone.utc) + timedelta(hours=i)
              for i in range(48)]
    result = dict(region=region, format="silam-f32-gzip-v2", block_hours=12,
                  tile_size=1, **GRID,
                  times=[stamp.isoformat().replace("+00:00", "Z") for stamp in stamps])
    if tiles:
        if tile_root is None:
            raise ValueError("Tile root is required when writing forecast tiles")
        for taxon in history.TAXA:
            folder = tile_root / taxon
            folder.mkdir(parents=True, exist_ok=True)
            for block in (0, 12):
                values = np.full((3, 12, 1, 1), tile_value, dtype="<f4")
                (folder / f"0_0_{block}.bin.gz").write_bytes(gzip.compress(values.tobytes(), mtime=0))
    return result


def write_manifest(root, region, run_day, *, tiles=False, tile_value=1):
    folder = root / "forecast" / region
    folder.mkdir(parents=True, exist_ok=True)
    data = manifest(region, run_day, tiles=tiles, tile_value=tile_value, tile_root=folder)
    (folder / "manifest.json").write_text(json.dumps(data))


def add_history_day(root, region, day, layers=("pollen", "onset"), size=64):
    result = {}
    for kind in layers:
        folder = root / "history" / region / day / kind
        folder.mkdir(parents=True, exist_ok=True)
        data=(gzip.compress(np.full((9,1,1),len(day)+len(kind),dtype='<f4').tobytes(),mtime=0)
              if kind=='pollen' else bytes([len(day)+len(kind)])*size)
        (folder / ("0_0.gz" if kind=='pollen' else "tile.gz")).write_bytes(data)
        result[kind] = {"size": len(data)}
    return result


def write_history_index(root, region, items):
    index_path = root / "history" / "index.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index = json.loads(index_path.read_text()) if index_path.exists() else {}
    index[region] = {"format":history.HISTORY_FORMAT,"grid": history.geometry(dict(**GRID)), "days": items}
    index_path.write_text(json.dumps(index))


class PointHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        for region in history.REGIONS:
            write_manifest(self.site, region, RUN_DAY)

    def tearDown(self):
        self.temp.cleanup()

    def test_rollover_retains_only_seven_days_and_deduplicates_snapshots(self):
        first, second = self.root / "first", self.root / "second"
        old_items = {}
        for age in (1, 2, 3, 5, 6, 8):  # age 4 is a real missing day
            day = (RUN_DAY - timedelta(days=age)).isoformat()
            old_items[day] = add_history_day(first, "regional", day)
        # An unindexed directory is also obsolete and must not enter the new site.
        (first / "history/regional/2026-12-20/pollen").mkdir(parents=True)
        write_history_index(first, "regional", old_items)

        duplicate_day = (RUN_DAY - timedelta(days=7)).isoformat()
        duplicate_items = {duplicate_day: add_history_day(second, "regional", duplicate_day)}
        write_history_index(second, "regional", duplicate_items)
        write_manifest(first, "regional", date.fromisoformat(duplicate_day), tiles=True, tile_value=11)
        write_manifest(second, "regional", date.fromisoformat(duplicate_day), tiles=True, tile_value=22)
        # Europe has the same age boundary and an independent regional date index.
        for age in (1, 2, 3, 5, 6, 8):
            day = (RUN_DAY - timedelta(days=age)).isoformat()
            items = add_history_day(first, "europe", day)
            index_path = first / "history/index.json"
            index = json.loads(index_path.read_text())
            index.setdefault("europe", {"format":history.HISTORY_FORMAT,"grid": history.geometry(GRID), "days": {}})["days"][day] = items
            index_path.write_text(json.dumps(index))
        write_manifest(first, "europe", date.fromisoformat(duplicate_day), tiles=True, tile_value=31)

        history.build(self.site, [first, second])
        index = json.loads((self.site / "history/index.json").read_text())
        expected = {(RUN_DAY - timedelta(days=age)).isoformat() for age in (1, 2, 3, 5, 6, 7)}
        for region in history.REGIONS:
            self.assertEqual(set(index[region]["days"]), expected)
            self.assertNotIn((RUN_DAY-timedelta(days=8)).isoformat(), index[region]["days"])
            self.assertFalse((self.site / "history" / region / (RUN_DAY-timedelta(days=8)).isoformat()).exists())
            for day in expected:
                self.assertTrue((self.site / "history" / region / day / "pollen").is_dir())
            self.assertFalse((self.site / "history" / region / (RUN_DAY-timedelta(days=4)).isoformat()).exists())
        self.assertFalse((self.site / "history/regional/2026-12-20").exists())
        data = np.frombuffer(gzip.decompress((self.site / "history/regional/2026-12-25/pollen/0_0.gz").read_bytes()),
                             dtype="<f4")
        self.assertTrue(np.all(data == 11))  # the first of two same-date forecast snapshots wins

    def test_size_eviction_counts_station_payload_and_never_uses_age_eight(self):
        old = self.root / "prior"
        items = {}
        for age in range(1, history.HISTORY_DAYS + 1):
            day = (RUN_DAY - timedelta(days=age)).isoformat()
            items[day] = add_history_day(old, "regional", day, size=500)
        write_history_index(old, "regional", items)
        reserve = self.root / "stations"
        station = reserve / "display.json"
        station.parent.mkdir()
        station.write_bytes(b"complete station display" * 200)
        for region in ("regional", "europe"):
            write_manifest(self.site, region, RUN_DAY)
        base = sum(path.stat().st_size for path in self.site.rglob("*") if path.is_file())
        reserved = sum(path.stat().st_size for path in reserve.rglob("*") if path.is_file())
        original_limit = history.LIMIT
        history.LIMIT = base + reserved + 2000
        try:
            history.build(self.site, [old], reserve=reserve)
        finally:
            history.LIMIT = original_limit

        index = json.loads((self.site / "history/index.json").read_text())
        self.assertTrue(station.is_file())
        total = (sum(path.stat().st_size for path in self.site.rglob("*") if path.is_file())+
                 sum(path.stat().st_size for path in reserve.rglob("*") if path.is_file()))
        self.assertLessEqual(total, base + reserved + 2000)
        self.assertEqual(len(index["regional"]["days"]), history.HISTORY_DAYS)
        self.assertTrue(all("onset" in layers for layers in index["regional"]["days"].values()))
        self.assertTrue(any("pollen" not in layers for layers in index["regional"]["days"].values()))
        self.assertNotIn((RUN_DAY-timedelta(days=8)).isoformat(), index["regional"]["days"])

    def test_legacy_hourly_history_migrates_to_daily_mean_and_end_of_day_states(self):
        prior=self.root/'legacy'
        day=(RUN_DAY-timedelta(days=1)).isoformat()
        pollen=prior/'history'/'regional'/day/'pollen'
        pollen.mkdir(parents=True)
        hourly=np.arange(9*24,dtype='<f4').reshape(9,24,1,1)
        (pollen/'0_0.gz').write_bytes(gzip.compress(hourly.tobytes(),mtime=0))
        index={'regional':{'grid':history.geometry(dict(**GRID)),
                           'days':{day:{'pollen':{'size':(pollen/'0_0.gz').stat().st_size}}}}}
        (prior/'history/index.json').write_text(json.dumps(index))
        history.build(self.site,[prior])
        data=np.frombuffer(gzip.decompress((self.site/'history'/'regional'/day/'pollen'/'0_0.gz').read_bytes()),
                           dtype='<f4')
        expected=[]
        for taxon in range(3):
            expected.extend([float(np.mean(hourly[taxon*3, :, 0, 0])),
                             float(hourly[taxon*3+1, 23, 0, 0]),
                             float(hourly[taxon*3+2, 23, 0, 0])])
        np.testing.assert_allclose(data,expected)


if __name__ == "__main__":
    unittest.main()
