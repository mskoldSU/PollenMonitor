"""Replay a combined SILAM file across New Year and through the archive path.

Run from repository root with python scripts/test_hazel.py corylusM7.rds combined.nc.
"""
from datetime import datetime
from pathlib import Path
import json
import subprocess
import sys
import tempfile

import netCDF4 as nc
import numpy as np

from export_birch import prepare, export


def write_weather(src, path, indices, first):
    with nc.Dataset(path, "w") as out:
        for name in ("rlon", "rlat", "time"):
            values = src[name][:]
            if name == "time":
                values = values[indices] - values[indices[0]] + nc.date2num(first, src[name].units)
            out.createDimension(name, len(values))
            var = out.createVariable(name, "f8", (name,))
            var.units = src[name].units
            var[:] = values
        out.date_utc = first.date().isoformat()
        for name in ("temp_mean", "vpd_max"):
            var = out.createVariable(name, "f4", ("time", "rlat", "rlon"))
            var.units = src[name].units
            var[:] = src[name][indices]


def replay(model, weather, root):
    forecast = root / "combined.nc"
    command = ["Rscript", "scripts/predict_birch.R", model, root, forecast, root, "hazel"]
    result = root / "hazel-onset.nc"
    with nc.Dataset(weather) as src:
        write_weather(src, forecast, [0, 1, 2], datetime(2027, 12, 31, 12))
        prepare(forecast, root)
        manifest = root / "hazel" / "manifest.json"
        days = json.loads(manifest.read_text())["days"]
        assert [d["state"] for d in days] == ["pre-risk", "missing", "missing"]
        assert days[0]["value"] == 0 and "value" not in days[1]
        subprocess.run(command, check=True)
        export(root, root / "hazel")
        days = json.loads(manifest.read_text())["days"]
        assert [d["state"] for d in days] == ["pre-risk", "forecast", "forecast"]
        with nc.Dataset(result) as ds:
            dates = nc.num2date(ds["time"][:], ds["time"].units)
            assert [d.strftime("%Y-%m-%d") for d in dates] == ["2028-01-01", "2028-01-02"]
            prob = ds["cumprob"][:]
            assert prob.shape == (2, 800, 750)
            np.testing.assert_array_equal(prob[0], ds["hazard"][0])
            assert np.all(prob[1] >= prob[0])
            assert prob[1].min() < 1
        result.unlink()
        write_weather(src, forecast, [2], datetime(2028, 1, 2, 12))
        assert subprocess.run(command, capture_output=True).returncode != 0
        write_weather(src, root / "regional-2028-01-01.nc", [1], datetime(2028, 1, 1, 12))
        subprocess.run(command, check=True)
        with nc.Dataset(result) as ds:
            np.testing.assert_array_equal(prob, ds["cumprob"][:])
        result.unlink()
        write_weather(src, forecast, [0], datetime(2028, 12, 10, 12))
        subprocess.run(command, check=True)
        assert not result.exists()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        replay(sys.argv[1], sys.argv[2], Path(tmp))
