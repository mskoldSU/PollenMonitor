"""One gzip stream per native tile, little-endian [field,time,y,x], unpadded edges."""
import gzip
from datetime import datetime
import numpy as np

TILE = 16
MISSING = -32768
# Source units, conversion to display units, quantization step, display units.
FIELDS = {
    "temp_2m": ({"K"}, 1, -273.15, .1, "°C"),
    "relat_humid_2m": ({"frac.", "1", "fraction"}, 100, 0, .1, "%"),
    "prec_rate": ({"kg/m2s", "kg m-2 s-1"}, 3600, 0, .01, "mm/h"),
    "windspeed_10m": ({"m/s", "m s-1"}, 1, 0, .1, "m/s"),
}


def encode(name, values):
    _, factor, shift, scale, _ = FIELDS[name]
    a = np.ma.asarray(values, dtype=float).filled(np.nan)
    if name == "relat_humid_2m":
        if np.nanmin(a) < -.05 or np.nanmax(a) > 1.05:
            raise ValueError("Unexpected relative humidity")
        a = np.clip(a, 0, 1)
    if name in ("prec_rate", "windspeed_10m") and np.nanmin(a) < 0:
        raise ValueError(f"Negative {name}")
    q = np.rint((a * factor + shift) / scale)
    if np.nanmin(q) <= MISSING or np.nanmax(q) > 32767:
        raise ValueError(f"Cannot encode {name}")
    return np.where(np.isfinite(q), q, MISSING).astype("<i2")


def export_hourly(ds, dims, dest, url):
    stamp = url.rsplit("_", 1)[1].split(".")[0]
    run = datetime.strptime(stamp, "%Y%m%d%H").isoformat() + "Z"
    folder = dest / "weather" / stamp
    folder.mkdir(parents=True, exist_ok=True)
    fields, metadata, sizes = [], [], []
    for name, (units, _, _, scale, unit) in FIELDS.items():
        v = ds[name]
        if v.dimensions != dims or v.units not in units:
            raise ValueError(f"Unexpected {name} dimensions or units")
        # SILAM reports time-mean flux at hourly endpoints. 1 kg/m² water = 1 mm.
        if name == "prec_rate" and getattr(v, "cell_methods", "") != "time: mean":
            raise ValueError("Expected mean precipitation flux")
        fields.append(encode(name, v[:]))
        metadata.append(dict(name=name, scale=scale, offset=0, unit=unit))
    _, ny, nx = fields[0].shape
    for j in range(0, ny, TILE):
        for i in range(0, nx, TILE):
            raw = b"".join(a[:, j:j+TILE, i:i+TILE].tobytes() for a in fields)
            data = gzip.compress(raw, compresslevel=6, mtime=0)
            assert gzip.decompress(data) == raw
            (folder / f"{j//TILE}_{i//TILE}.bin.gz").write_bytes(data)
            sizes.append(len(data))
    return dict(format="i16le-gzip-v1", run=run, path=f"weather/{stamp}",
                tile_size=TILE, missing=MISSING, fields=metadata,
                compressed_bytes=sum(sizes), median_tile_bytes=int(np.median(sizes)))
