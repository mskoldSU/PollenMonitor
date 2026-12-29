"""Offline checks for durable Open-Meteo data and source transitions."""

import gzip
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch

import station_weather as weather

NOW = datetime(2026, 12, 29, 5, tzinfo=timezone.utc)
SITES = {"stockholm": {"latitude": 59.36561, "longitude": 18.05964},
         "kiruna": {"latitude": 67.84906, "longitude": 20.30242}}
META = {"stations": SITES, "years": {"2026": {}}}


def fixture(endpoint, params, *, change=0, drop=None, short=False):
    first, last = params["start_date"], params["end_date"]
    length = 24 * ((last - first).days + 1)
    times = [(weather.midnight(first) + i * weather.HOUR).strftime("%Y-%m-%dT%H:%M")
             for i in range(length)]
    variables = params["hourly"].split(",")
    payloads = []
    for lat, lon in zip(params["latitude"].split(","), params["longitude"].split(",")):
        data = {"time": times[:-1] if short else times}
        for variable in variables:
            value = None if variable == drop else 1 + change
            data[variable] = [value] * length
        payloads.append({"latitude": float(lat), "longitude": float(lon), "utc_offset_seconds": 0,
                         "hourly": data, "hourly_units": {k: weather.VARIABLES[k] for k in variables}})
    return payloads if len(payloads) > 1 else payloads[0]


class StationWeatherTest(unittest.TestCase):
    def test_batch_alignment_units_and_missing_probability(self):
        day = date(2026, 12, 23)
        batch = list(SITES.items())
        data = weather.load_batch(fixture, batch, weather.ARCHIVE, day, day)
        self.assertEqual(list(data), list(SITES))
        rows = list(data["stockholm"])
        self.assertEqual(len(rows), 24)
        self.assertEqual(rows[0][0], weather.midnight(day))
        self.assertEqual(rows[23][0], weather.midnight(day) + 23 * weather.HOUR)
        self.assertIsNone(rows[0][1][weather.PROBABILITY])
        with self.assertRaisesRegex(ValueError, "misaligned UTC hours"):
            weather.load_batch(lambda *args: fixture(*args, short=True), batch, weather.FORECAST, day, day)

        def wrong_unit(*args):
            payloads = fixture(*args)
            payloads[0]["hourly_units"]["wind_speed_10m"] = "km/h"
            return payloads

        with self.assertRaisesRegex(ValueError, "wind_speed_10m"):
            weather.load_batch(wrong_unit, batch, weather.FORECAST, day, day)

    def test_reruns_update_latest_keep_first_day_and_span_new_year(self):
        data = weather.refresh({}, META, fixture, NOW)
        issue = NOW + weather.HOUR
        key = weather.key_for(issue)
        streams = data["2026"]["stockholm"]
        self.assertEqual(streams["firstDay"][key][1], 1)
        self.assertEqual(streams["forecast"][key][1], 1)
        weather.refresh(data, META, lambda *args: fixture(*args, change=2), NOW + timedelta(minutes=10))
        self.assertEqual(streams["firstDay"][key][1], 1)
        self.assertEqual(streams["forecast"][key][1], 3)
        latest = NOW + timedelta(minutes=20)
        weather.refresh(data, META, lambda *args: fixture(*args, change=4, drop="wind_speed_10m"), latest)
        self.assertEqual(streams["forecast"][key][1], 3)
        self.assertEqual(len(data["2027"]["stockholm"]["forecast"]), 13 * 24)
        self.assertEqual(len(streams["era5"]), 357 * 24)
        self.assertIsNone(streams["era5"]["0"][1 + weather.PROBABILITY])
        self.assertEqual(weather.missing_archive_start(
            data, 2026, list(SITES.items()), date(2026, 12, 23), NOW.date()), date(2026, 12, 15))

    def test_outage_and_partial_publish_preserve_prior_data(self):
        data = weather.refresh({}, META, fixture, NOW)
        snapshot = json.dumps(data)
        with self.assertRaisesRegex(ValueError, "No Open-Meteo batch"):
            weather.refresh(data, META, lambda *_: (_ for _ in ()).throw(URLError("offline")), NOW)
        self.assertEqual(json.dumps(data), snapshot)
        moment = NOW - 4 * weather.HOUR
        an_hour = weather.key_for(moment)
        values = [None] * len(weather.VARIABLES)
        values[0] = 100
        weather.store(data, "stockholm", moment, "era5", NOW.isoformat(), values)
        # A partial archive row may not displace a complete recent model row.
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            weather.publish(data, folder)
            index = json.loads((folder / "weather-metadata.json").read_text())
            self.assertEqual(index["years"]["2027"], ["kiruna", "stockholm"])
            file = json.loads((folder / "2026/stockholm/weather.json").read_text())
            self.assertEqual(file["hours"][0][0], weather.SOURCE_INDEX["era5"])
            self.assertEqual(file["hours"][int(an_hour)][0], weather.SOURCE_INDEX["recent"])
            self.assertEqual(file["hours"][int(an_hour)][2], 1)
            self.assertEqual(file["hours"][0][2 + weather.PROBABILITY], None)
            self.assertEqual(len(file["retrievedAt"]), 1)

    def test_durable_snapshot_can_be_restored_without_the_api(self):
        data = weather.refresh({}, META, fixture, NOW)
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            archive = folder / "weather.json.gz"
            original = gzip.compress(json.dumps({
                "schema": 1, "variables": list(weather.VARIABLES), "years": data,
            }).encode())
            archive.write_bytes(original)
            stations = folder / "metadata.json"
            stations.write_text(json.dumps(META))
            dest = folder / "site"
            argv = ["station_weather.py", "--archive", str(archive), "--site", str(dest)]
            with patch.object(weather, "request", side_effect=URLError("offline")), \
                 patch.object(weather.time, "sleep"), \
                 patch("sys.argv", argv + ["--stations", str(stations)]):
                self.assertEqual(weather.main(), 1)
            self.assertEqual(archive.read_bytes(), original)
            self.assertFalse(dest.exists())
            with patch.object(weather, "request", side_effect=AssertionError("API used")), \
                 patch("sys.argv", argv + ["--publish-only"]):
                self.assertEqual(weather.main(), 0)
            self.assertTrue((dest / "2027" / "stockholm" / "weather.json").exists())


if __name__ == "__main__":
    unittest.main()
