"""Offline checks for station onset, issued pollen, and archive migration."""

import gzip
import importlib.util
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

import station_onset as onset
import station_pollen_models as pollen
import station_weather as weather

NOW = datetime(2026,12,29,12,tzinfo=timezone.utc)
ID = "stockholm"


class StationForecastTest(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("numpy"), "Native SILAM build has NumPy")
    def test_silam_phenology_stencil(self):
        import numpy as np

        weights = np.array([[0.5, 0.5], [0, 0]])
        points = {ID: (0, 0, weights)}
        evidence = {ID: np.array([False, False])}
        source = np.ma.masked_invalid([
            [[0, 1], [float("nan"), 9]],
            [[0.2, 0], [9, 9]],
            [[0, float("nan")], [9, 9]],
            [[0, 1.5], [9, 9]],
            [[0, 0], [9, 9]],
        ])
        self.assertEqual(pollen.sample_field(source, points, 5, upper=pollen.FRACTION_LIMIT,
                                            evidence=evidence)[ID], [0.5, 0.1, None, None, 0.0])
        self.assertTrue(evidence[ID].all())

    def test_weather_archive_migration_preserves_precision_and_null(self):
        old = [NOW.isoformat(), 3.141592653589793, *([0]*10)]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/"old.json.gz"
            path.write_bytes(gzip.compress(json.dumps({"schema":1,"variables":list(weather.VARIABLES)[:-1],
                "years":{"2026":{ID:{"era5":{"0":old},"firstDay":{"0":old}}}}}).encode()))
            migrated = weather.load_archive(path)["2026"][ID]
            self.assertEqual(migrated["era5"]["0"], old + [None])
            self.assertEqual(migrated["firstDay"]["0"], old + [None])
            self.assertEqual(weather.missing_archive_start(
                {"2026":{ID:migrated}},2026,[(ID,{})],date(2026,1,1),date(2026,12,29)),date(2026,1,1))

    def test_local_days_and_preceding_hour_total(self):
        keys=list(weather.VARIABLES)
        for day,hours in [(date(2026,3,29),23),(date(2026,10,25),25)]:
            first=onset.local_midnight(day)
            self.assertEqual(onset.local_midnight(day+onset.DAY)-first, timedelta(hours=hours))
            data={"2026":{ID:{"recent":{},"era5":{}}}}
            stream=data["2026"][ID]["recent"]
            for i in range(hours+1):
                row=[None]*len(keys)
                for key,value in {"temperature_2m":2,"wind_speed_10m":3,"vapour_pressure_deficit":0.5,
                                  "rain":999,"precipitation":i}.items():
                    row[keys.index(key)]=value
                at=first+timedelta(hours=i)
                stream[weather.key_for(at)]=[NOW.isoformat(),*row]
            values,sources,stamp=onset.aggregate_day(day,ID,data,NOW)
            self.assertEqual(values[:2],[2,sum(range(1,hours+1))])
            self.assertAlmostEqual(values[2],10.8)
            self.assertEqual(values[3],0.5)
            self.assertEqual(sources,["recent"])
            self.assertEqual(stamp,NOW.isoformat())
            lost=weather.key_for(first+timedelta(hours=1))
            data["2026"][ID]["era5"][lost]=stream.pop(lost)
            self.assertEqual(onset.aggregate_day(day,ID,data,NOW)[0],[None,None,None,None])

    def test_doy_leap_chilling_rolling_and_gaps(self):
        first,last=date(2023,11,1),date(2024,10,30)
        daily={day:([4,3,18,1],["era5_seamless"],NOW.isoformat()) for day in onset.dates(first,last)}
        rows={day:(status,values) for day,status,values in onset.design(daily,2024,"birch",last)}
        self.assertEqual(rows[date(2024,2,28)],("before-risk",None))
        self.assertEqual(rows[date(2024,2,29)],("risk",(60,0.5,121,4,22,18,1)))
        self.assertEqual(rows[date(2024,10,27)],("after-risk",None))
        del daily[date(2024,3,2)]
        rows={day:(status,values) for day,status,values in onset.design(daily,2024,"birch",last)}
        self.assertEqual(rows[date(2024,3,1)][1][1],1)
        self.assertEqual(rows[date(2024,3,20)],("unavailable",None))
        hazel={day:(status,values) for day,status,values in onset.design(daily,2024,"hazel",last)}
        self.assertEqual(hazel[date(2024,1,2)],("risk",(8,4,1)))
        self.assertEqual(hazel[date(2024,4,10)],("after-risk",None))

    def test_issue_policy_and_missing_vs_zero(self):
        taxon=pollen.TAXA["birch"][0]
        anchor=datetime(2026,12,29,0,tzinfo=timezone.utc)
        valid=anchor+timedelta(hours=14)

        def vintage(issued,value,retrieved):
            return {"source":"regional","issuedAt":issued,"retrievedAt":retrieved,"times":[valid.isoformat()],
                    "taxa":{"birch":taxon},"stations":{ID:{"birch":[value]}}}

        first=vintage(anchor.isoformat(),0,(anchor+timedelta(hours=3)).isoformat())
        duplicate={**first,"retrievedAt":NOW.isoformat()}
        self.assertEqual(pollen.asset_name(first),pollen.asset_name(duplicate))
        latest=vintage(NOW.isoformat(),5,NOW.isoformat())
        self.assertNotEqual(pollen.asset_name(first),pollen.asset_name(latest))
        saved={}
        for candidate in [first,latest,vintage((NOW+timedelta(hours=1)).isoformat(),None,NOW.isoformat())]:
            pollen.ingest(saved,candidate)
        pollen.ingest(saved,{**latest,"source":"cams","issuedAt":None,"retrievedAt":(valid+timedelta(hours=1)).isoformat()})
        self.assertNotIn("cams",saved["2026"][ID][taxon])
        with tempfile.TemporaryDirectory() as folder:
            dest=Path(folder)
            file=dest/"2026"/ID/"pollen-models.json"
            pollen.publish(saved,dest,NOW)
            self.assertEqual(json.loads(file.read_text())["series"][taxon]["regional"][0][1],5)
            pollen.publish(saved,dest,valid+timedelta(hours=1))
            self.assertEqual(json.loads(file.read_text())["series"][taxon]["regional"][0][1],0)

    def test_cams_nulls_and_independent_partial_batch(self):
        axes=[(datetime.combine(NOW.date(),datetime.min.time())+i*weather.HOUR).strftime("%Y-%m-%dT%H:%M")
              for i in range(168)]
        stations={str(i):(59.4,18.1) for i in range(6)}

        def fake(endpoint,params):
            self.assertEqual(endpoint,pollen.API)
            self.assertEqual(params["domains"],"cams_europe")
            if "," in params["latitude"]:
                return []
            return {"latitude":59.4,"longitude":18.1,"utc_offset_seconds":0,
                    "hourly":{"time":axes,"birch_pollen":[0]+[None]*167},
                    "hourly_units":{"birch_pollen":pollen.UNITS}}

        result=pollen.collect_cams(stations,fake,lambda:NOW)
        self.assertEqual(list(result["stations"]),["5"])
        self.assertEqual(result["stations"]["5"]["birch"][:2],[0,None])
        self.assertIsNone(result["issuedAt"])
        self.assertNotIn("hazel",result["taxa"])
        self.assertIsNone(result["taxa"]["olive"])

    def test_existing_vintage_is_not_uploaded_again(self):
        path=Path("regional-20261229T000000Z-digest.json.gz")
        known=json.dumps({"assets":[{"name":path.name,"state":"uploaded"}]})
        with patch.object(pollen.subprocess,"run",return_value=CompletedProcess([],0,known,"")) as run:
            pollen.upload_vintage(path,"test-release","Title","Notes")
            run.assert_called_once_with(["gh","release","view","test-release","--json","assets"],
                                        capture_output=True,text=True)

    def test_phenology_index_keeps_legacy_data_and_physical_zero(self):
        taxon = pollen.TAXA["birch"][0]
        issued = "2026-12-31T00:00:00Z"
        times = ["2026-12-31T23:00:00Z","2027-01-01T00:00:00Z"]
        original = {"source":"regional","issuedAt":issued,"retrievedAt":issued,"times":times,
                    "taxa":{"birch":taxon},"stations":{ID:{"birch":[2,1]}}}
        enriched = {**original, "phenology": {ID:{"birch":{
            "pollenLeft":[0.12345678912345678,0.0], "heatSum":[None,7.25]}}},
            "phenologySupport":{ID:{"birch":True}}}
        concentrations, phenology = {}, {}
        pollen.ingest(concentrations,original,phenology)
        self.assertEqual(phenology,{})
        self.assertNotEqual(pollen.asset_name(original),pollen.asset_name(enriched))
        pollen.ingest(concentrations,enriched,phenology)
        self.assertEqual(phenology["2027"][ID][taxon]["pollenLeft"]["regional"]
                         ["2027-01-01T00:00:00+00:00"][1][0],0.0)
        with tempfile.TemporaryDirectory() as work:
            dest = Path(work)
            pollen.publish(concentrations,dest,NOW,phenology)
            first = json.loads((dest/"2026"/ID/"pollen-models.json").read_text())
            second = json.loads((dest/"2027"/ID/"pollen-models.json").read_text())
            self.assertEqual(first["series"][taxon]["regional"][0][1],2)
            self.assertEqual(first["phenology"][taxon]["pollenLeft"]["regional"][0][1],0.12345678912345678)
            self.assertNotIn("heatSum",first["phenology"][taxon])
            self.assertEqual(second["phenology"][taxon]["heatSum"]["regional"][0][:2],[0,7.25])
        omitted = {}
        pollen.ingest({}, {**enriched,"phenologySupport":{ID:{"birch":False}}}, omitted)
        self.assertEqual(omitted,{})


if __name__=="__main__":
    unittest.main()
