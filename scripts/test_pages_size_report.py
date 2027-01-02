import json
from pathlib import Path
import tempfile
import unittest

from pages_size_report import summarize


class PagesSizeReportTest(unittest.TestCase):
    def test_reports_daily_horizons_history_and_no_hourly_weather_tiles(self):
        with tempfile.TemporaryDirectory() as work:
            site=Path(work)
            for region,dates in {'regional':['2027-01-02','2027-01-03'],
                                 'europe':['2027-01-02']}.items():
                folder=site/'forecast'/region
                folder.mkdir(parents=True)
                days=[{'date':day,'tile_count':3,'compressed_bytes':120} for day in dates]
                (folder/'manifest.json').write_text(json.dumps({'days':days}))
            history={'regional':{'days':{'2027-01-01':{'pollen':{'size':60}}}},
                     'europe':{'days':{}}}
            (site/'history').mkdir()
            (site/'history/index.json').write_text(json.dumps(history))
            (site/'forecast/regional/weather').mkdir()
            report=summarize(site)
            self.assertEqual(len(report['daily_maps']['regional']),2)
            self.assertEqual(report['components']['daily_map_forecasts'],360)
            self.assertEqual(report['components']['daily_map_history'],60)
            self.assertEqual(report['components']['hourly_full_grid_weather_tiles'],0)


if __name__=='__main__':
    unittest.main()
