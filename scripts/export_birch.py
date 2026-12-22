"""Publish forecast-day onset manifests, even when model inputs are unavailable."""
import argparse
import gzip
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import netCDF4 as nc
import numpy as np


def calendar(first, last, species):
    # November starts the upcoming winter season for both taxa.
    for offset in range((last-first).days+1):
        day = first + timedelta(days=offset)
        jan = date(day.year + (day.month >= 11), 1, 1)
        start, end = (60, 300) if species == "birch" else (1, 100)
        doy = (day-jan).days+1
        if doy < start:
            yield dict(date=str(day), state="pre-risk", value=0)
        else:
            target = min(day, jan+timedelta(days=end-1))
            yield dict(date=str(day), state="missing", target=str(target))


def prepare(weather, root):
    with nc.Dataset(weather) as ds:
        dates = nc.num2date(ds["time"][:], ds["time"].units)
        first, last = [date.fromisoformat(d.strftime("%Y-%m-%d")) for d in (dates[0], dates[-1])]
        x, y = [np.asarray(ds[k][:], dtype=float) for k in ("rlon", "rlat")]
        assert (len(x), len(y)) == (750, 800)
        for species in ("birch", "hazel"):
            dest = root/species
            dest.mkdir(parents=True, exist_ok=True)
            meta = dict(species=species, variable="cumprob", generated=datetime.now(timezone.utc).isoformat(),
                        nx=len(x), ny=len(y), x0=x[0], y0=y[0],
                        dx=(x[-1]-x[0])/(len(x)-1), dy=(y[-1]-y[0])/(len(y)-1),
                        days=list(calendar(first, last, species)))
            (dest/"manifest.json").write_text(json.dumps(meta, indent=2))
            if any(d["state"] == "missing" for d in meta["days"]):
                print(f"{species}=true")
            else:
                print(f"{species}=false")


def export(src, dest):
    meta = json.loads((dest/"manifest.json").read_text())
    with nc.Dataset(src/(meta["species"]+"-onset.nc")) as ds:
        dates = [d.strftime("%Y-%m-%d") for d in nc.num2date(ds["time"][:], ds["time"].units)]
        var = ds["cumprob"]
        assert var.dimensions == ("time", "rlat", "rlon")
        assert ds.first_forecast_date == meta["days"][0]["date"]
        for axis, key in (("rlon", "x"), ("rlat", "y")):
            coords = meta[key+"0"] + np.arange(meta["n"+key])*meta["d"+key]
            np.testing.assert_allclose(ds[axis][:], coords, atol=1e-5)
        previous = 0
        for day in meta["days"]:
            if day["state"] == "pre-risk":
                continue
            target = day["target"]
            a = np.ma.asarray(var[dates.index(target)], dtype="<f4").filled(np.nan)
            assert a.shape == (800, 750) and np.all((previous <= a) & (a <= 1))
            previous = a
            filename = target+".bin.gz"
            with gzip.open(dest/filename, "wb", compresslevel=6) as f:
                f.write(a.tobytes())
            day.update(file=filename, state="held" if target != day["date"] else "forecast")
        meta["model"] = ds.model
        tmp = dest/"manifest.tmp"
        tmp.write_text(json.dumps(meta, indent=2))
        tmp.replace(dest/"manifest.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--weather", type=Path)
    source.add_argument("--src", type=Path)
    parser.add_argument("--dest", type=Path, required=True)
    args = parser.parse_args()
    if args.weather:
        prepare(args.weather, args.dest)
    else:
        export(args.src, args.dest)
