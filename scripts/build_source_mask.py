"""Build the static SILAM source proxy from full-resolution pollen-left fields."""
import argparse, base64, json
from datetime import datetime, timezone
from pathlib import Path
import netCDF4 as nc
import numpy as np

URL = "https://thredds.silam.fmi.fi/thredds/dodsC/silam_regional_pollen_v6_1/silam_regional_pollen_v6_1_best.ncd"
TAXA = ("ALDER_m22", "BIRCH_m22", "HAZEL_m23")

def build(all_hours=False):
    with nc.Dataset(URL) as ds:
        v0 = ds["poll_left_POLLEN_" + TAXA[0]]
        assert v0.ndim == 3, v0.dimensions
        td, yd, xd = v0.dimensions
        x, y = [np.asarray(ds[d][:], dtype=float) for d in (xd, yd)]
        assert x.ndim == y.ndim == 1
        assert np.allclose([x.min(), x.max(), y.min(), y.max()],
                           [-5.515, 11.337502, -9.510, 8.467501], atol=.002), (xd, yd, x[[0,-1]], y[[0,-1]])
        assert np.allclose(np.diff(x), np.diff(x)[0], atol=1e-5)
        assert np.allclose(np.diff(y), np.diff(y)[0], atol=1e-5)
        nt = v0.shape[0]
        if nt == 0:
            raise ValueError("No available time steps")
        ids = np.arange(nt) if all_hours else np.unique(np.linspace(0, nt-1, min(5,nt), dtype=int))
        tv = ds[td]
        dates = [d.isoformat() for d in nc.num2date(tv[ids], tv.units, getattr(tv,"calendar","standard"))]
        out = dict(dataset=URL, generated=datetime.now(timezone.utc).isoformat(),
                   times=dates, available_hours=nt, nx=len(x), ny=len(y),
                   x0=float(x[0]), y0=float(y[0]), dx=float(np.diff(x)[0]), dy=float(np.diff(y)[0]),
                   encoding="2-bit little-endian, row-major y,x; 0=all sampled zero, 1=any positive, 2=unknown",
                   taxa={})
        for taxon in TAXA:
            v = ds["poll_left_POLLEN_" + taxon]
            assert v.dimensions == v0.dimensions and v.shape == v0.shape
            pos = np.zeros(v.shape[1:], bool)
            all_valid = np.ones_like(pos)
            for i in ids:
                a = np.ma.asarray(v[int(i), :, :], dtype=np.float64).filled(np.nan)
                valid = np.isfinite(a) & (a >= 0)
                all_valid &= valid
                pos |= valid & (a > 0)
            mask = np.where(pos, 1, np.where(all_valid, 0, 2)).astype(np.uint8).ravel()
            padded = np.pad(mask, (0, (-mask.size) % 4))
            packed = padded[0::4] | (padded[1::4]<<2) | (padded[2::4]<<4) | (padded[3::4]<<6)
            counts = np.bincount(mask, minlength=3).tolist()
            if counts[0] + counts[1] == 0:
                raise ValueError("No valid cells for " + taxon)
            out["taxa"][taxon] = dict(data=base64.b64encode(packed.tobytes()).decode(), counts=counts)
            print(taxon, dict(zero=counts[0], positive=counts[1], unknown=counts[2]), flush=True)
    path = Path(__file__).resolve().parents[1] / "source-mask.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, separators=(",",":"))+"\n")
    tmp.replace(path)
    print("Wrote", path, "using", len(ids), "timestamps:", dates)

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--all-hours", action="store_true", help="Use every hourly field rather than five snapshots (larger download).")
    build(p.parse_args().all_hours)
