import unittest
from datetime import datetime, timedelta, timezone

import numpy as np

from daily_silam import aggregate_day, complete_days
from export_silam import write_daily_tiles
import gzip
from pathlib import Path
import tempfile


class DailySilamTest(unittest.TestCase):
    def test_exact_utc_endpoints_and_domain_horizons(self):
        run = datetime(2027, 1, 2, tzinfo=timezone.utc)
        times = [run + timedelta(hours=h) for h in range(1, 24 * 5 + 1)]
        source = "https://example.test/SILAM-POLLEN-europe_v6_1_2027010200.nc4"
        days = complete_days(source, times, "europe")
        self.assertEqual(len(days), 5)
        self.assertEqual(days[0][1:], (0, 24))
        self.assertEqual(days[-1][1:], (96, 120))
        self.assertEqual(days[0][0].date().isoformat(), "2027-01-02")
        regional = complete_days(source, times, "regional")
        self.assertEqual(len(regional), 2)

    def test_missing_or_irregular_utc_endpoint_is_rejected(self):
        run = datetime(2027, 1, 2, tzinfo=timezone.utc)
        times = [run + timedelta(hours=h) for h in range(1, 49)]
        source = "https://example.test/SILAM-POLLEN-regional_v6_1_2027010200.nc4"
        with self.assertRaisesRegex(ValueError, "contiguous"):
            complete_days(source, times[:8] + times[9:], "regional")
        with self.assertRaisesRegex(ValueError, "complete UTC forecast day"):
            complete_days(source, times[:-1], "regional")

    def test_mean_and_end_of_day_states_preserve_zero_and_missing(self):
        concentration = np.broadcast_to(np.arange(24, dtype=np.float32)[:, None, None],
                                        (24, 1, 2)).copy()
        concentration[0, 0, 0] = np.nan
        concentration[:, 0, 1] = np.nan
        heat = np.arange(24, dtype=np.float32)[:, None, None] * 2
        left = np.arange(24, dtype=np.float32)[:, None, None] / 24
        heat = np.broadcast_to(heat, (24, 1, 2)).copy()
        left = np.broadcast_to(left, (24, 1, 2)).copy()
        concentration[1:, 0, 0] = 0
        heat[-1, 0, 1] = np.nan
        left[-1, 0, 1] = np.nan
        daily = aggregate_day(concentration, heat, left)
        self.assertEqual(daily.shape, (3, 1, 2))
        self.assertEqual(daily[0, 0, 0], 0)
        self.assertTrue(np.isnan(daily[0, 0, 1]))
        self.assertEqual(daily[1, 0, 0], 46)
        self.assertEqual(daily[2, 0, 0], np.float32(23 / 24))
        self.assertTrue(np.isnan(daily[1:, 0, 1]).all())

    def test_daily_tile_roundtrip_is_float32_gzip_with_three_daily_fields(self):
        values=np.array([[[0,1],[2,3]],[[10,11],[12,13]],[[.8,.7],[.6,.5]]],dtype='<f4')
        with tempfile.TemporaryDirectory() as work:
            count,size,_=write_daily_tiles(Path(work),'2027-01-02','BIRCH_m22',values)
            path=Path(work)/'days/2027-01-02/BIRCH_m22/0_0.bin.gz'
            decoded=np.frombuffer(gzip.decompress(path.read_bytes()),dtype='<f4').reshape(3,2,2)
            self.assertEqual(count,1)
            self.assertEqual(size,path.stat().st_size)
            np.testing.assert_array_equal(decoded,values)


if __name__ == "__main__":
    unittest.main()
