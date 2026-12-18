"""Build the static SILAM source proxy from full-resolution pollen-left fields."""
import argparse, base64, json
from datetime import datetime, timezone
from pathlib import Path
import netCDF4 as nc
import numpy as np

DATASETS = {"regional": "silam_regional_pollen_v6_1", "europe": "silam_europe_pollen_v6_1_1"}
EXPECTED = {"regional": (800,750,[-5.515,11.337502,-9.510,8.467501]),
            "europe": (459,549,[-14.9,39.9,-29.9,15.9])}
TAXA = ("ALDER_m22", "BIRCH_m22", "HAZEL_m23")

def build(region="regional"):
    name = DATASETS[region]
    URL = f"https://thredds.silam.fmi.fi/thredds/dodsC/{name}/{name}_best.ncd"
    ny, nx, extent = EXPECTED[region]
    with nc.Dataset(URL) as ds:
        v0 = ds["poll_left_POLLEN_" + TAXA[0]]
        assert v0.ndim == 3, v0.dimensions
        td, yd, xd = v0.dimensions
        x, y = [np.asarray(ds[d][:], dtype=float) for d in (xd, yd)]
        assert x.ndim == y.ndim == 1
        assert np.allclose([x.min(), x.max(), y.min(), y.max()],
                           extent, atol=.002), (xd, yd, x[[0,-1]], y[[0,-1]])
        assert np.allclose(np.diff(x), np.diff(x)[0], atol=1e-5)
        assert np.allclose(np.diff(y), np.diff(y)[0], atol=1e-5)
        pole = ds[v0.grid_mapping]
        if v0.shape[1:] != (ny, nx) or pole.grid_mapping_name != "rotated_latitude_longitude":
            raise ValueError("Unexpected grid")
        if not np.isclose(getattr(pole, "north_pole_grid_longitude", 0), 0):
            raise ValueError("Nonzero north_pole_grid_longitude not supported")
        projection = dict(pole=float(pole.grid_north_pole_latitude),
                          centralLon=float((pole.grid_north_pole_longitude + 360) % 360 - 180))
        if region == "regional" and not np.allclose([projection["pole"], projection["centralLon"]], [26.7, 15]):
            raise ValueError("Regional projection differs from viewer")
        tv = ds[td]
        hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        calendar = getattr(tv, "calendar", "standard")
        i = nc.date2index(hour.replace(tzinfo=None), tv, calendar=calendar, select="nearest")
        timestamp = nc.num2date(tv[i], tv.units, calendar).isoformat() + "Z"
        out = dict(dataset=URL, region=region, projection=projection, timestamp=timestamp, nx=len(x), ny=len(y),
                   x0=float(x[0]), y0=float(y[0]),
                   dx=float((x[-1]-x[0])/(len(x)-1)), dy=float((y[-1]-y[0])/(len(y)-1)),
                   encoding="2-bit little-endian, row-major y,x; 0=zero, 1=positive, 2=missing",
                   taxa={})
        for taxon in TAXA:
            v = ds["poll_left_POLLEN_" + taxon]
            assert v.dimensions == v0.dimensions and v.shape == v0.shape
            a = np.ma.asarray(v[i, :, :], dtype=np.float64).filled(np.nan)
            valid = np.isfinite(a) & (a >= 0)
            mask = np.where(valid, a > 0, 2).astype(np.uint8).ravel()
            padded = np.pad(mask, (0, (-mask.size) % 4))
            packed = padded[0::4] | (padded[1::4]<<2) | (padded[2::4]<<4) | (padded[3::4]<<6)
            counts = np.bincount(mask, minlength=3).tolist()
            if counts[0] + counts[1] == 0:
                raise ValueError("No valid cells for " + taxon)
            out["taxa"][taxon] = dict(data=base64.b64encode(packed.tobytes()).decode(), counts=counts)
            print(taxon, {label: f"{count} ({count/mask.size:.4%})"
                          for label, count in zip(("zero", "positive", "missing"), counts)})
    path = Path(__file__).resolve().parents[1] / ("source-mask.json" if region == "regional" else "source-mask-europe.json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, separators=(",",":"))+"\n")
    tmp.replace(path)
    print("Wrote", path, "for", timestamp)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--region", choices=DATASETS, default="regional")
    build(p.parse_args().region)
