"""Publish versioned daily SILAM pollen grids for map rendering."""
import argparse
import gzip
import json
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import netCDF4 as nc
import numpy as np

from archive_weather import daily_weather
from benchmark_silam import latest, TAXA, TILE
from daily_silam import aggregate_day, complete_days, run_time
from station_pollen_models import json_gzip, sample_silam, station_coordinates


EXPECTED = {"regional": (750, 800, 26.7, 15), "europe": (549, 459, 30, 0)}
FIELDS = ("cnc_mean", "heatsum_eod", "poll_left_eod")


def variable_array(ds, prefix, taxon, td, yd, xd, times=slice(None)):
    name = prefix + "POLLEN_" + taxon
    variable = ds[name]
    index = []
    kept = []
    for dim in variable.dimensions:
        if dim in (td, yd, xd):
            index.append(times if dim == td else slice(None))
            kept.append(dim)
        else:
            if prefix != "cnc_" or dim not in ds.variables or ds[dim].ndim != 1:
                raise ValueError(f"Unexpected SILAM dimension {name}: {dim}")
            levels = np.asarray(ds[dim][:], dtype=float)
            level = int(np.argmin(abs(levels - 12.5)))
            if not np.isclose(levels[level], 12.5):
                raise ValueError(f"No 12.5 m pollen level in {name}: {levels}")
            index.append(level)
    if set(kept) != {td, yd, xd}:
        raise ValueError(f"Unexpected SILAM dimensions {name}: {variable.dimensions}")
    array = np.ma.asarray(variable[tuple(index)], dtype=np.float32).filled(np.nan)
    array = np.transpose(array, [kept.index(dim) for dim in (td, yd, xd)])
    if array.ndim != 3:
        raise ValueError(f"Unexpected SILAM array shape {name}: {array.shape}")
    return array, getattr(variable, "units", "")


def write_daily_tiles(dest, date, taxon, fields):
    folder = dest / "days" / date / taxon
    folder.mkdir(parents=True, exist_ok=True)
    ny, nx = fields.shape[1:]
    sizes = []
    for j in range(0, ny, TILE):
        for i in range(0, nx, TILE):
            key = f"{j // TILE}_{i // TILE}"
            raw = np.ascontiguousarray(fields[:, j:j + TILE, i:i + TILE], dtype="<f4").tobytes()
            path = folder / f"{key}.bin.gz"
            with gzip.open(path, "wb", compresslevel=6) as output:
                output.write(raw)
            with gzip.open(path, "rb") as source:
                if source.read() != raw:
                    raise ValueError(f"Daily Float32 tile roundtrip mismatch: {path}")
            sizes.append(path.stat().st_size)
    return len(sizes), sum(sizes), sizes


def export(region, work, dest, weather_dest=None, forecast_weather_dest=None,
           station_metadata=None, station_output=None):
    work.mkdir(parents=True, exist_ok=True)
    dest.mkdir(parents=True, exist_ok=True)
    url = latest(region)
    path = work / (region + ".nc4")
    start = time.monotonic()
    try:
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error",
                        "--retry", "2", "--connect-timeout", "30", "--max-time", "1200",
                        "--output", str(path), url], check=True)
        download_seconds = time.monotonic() - start
        download_bytes = path.stat().st_size
        with nc.Dataset(path) as ds:
            v0 = ds["poll_left_POLLEN_" + TAXA[0]]
            td, yd, xd = v0.dimensions
            x, y = (np.asarray(ds[d][:], dtype=float) for d in (xd, yd))
            nx, ny = len(x), len(y)
            pole = ds[v0.grid_mapping]
            projection = dict(pole=float(pole.grid_north_pole_latitude),
                              centralLon=float((pole.grid_north_pole_longitude + 360) % 360 - 180))
            if pole.grid_mapping_name != "rotated_latitude_longitude":
                raise ValueError("SILAM grid is not rotated latitude/longitude")
            if not np.isclose(getattr(pole, "north_pole_grid_longitude", 0), 0):
                raise ValueError("Unexpected rotated-pole grid longitude")
            if not np.allclose([nx, ny, projection["pole"], projection["centralLon"]], EXPECTED[region]):
                raise ValueError(f"Unexpected {region} grid: {nx} x {ny}, {projection}")
            dx, dy = (x[-1] - x[0]) / (nx - 1), (y[-1] - y[0]) / (ny - 1)
            if not np.allclose(x, x[0] + np.arange(nx) * dx, atol=1e-5, rtol=0):
                raise ValueError("SILAM x coordinates are not regular")
            if not np.allclose(y, y[0] + np.arange(ny) * dy, atol=1e-5, rtol=0):
                raise ValueError("SILAM y coordinates are not regular")
            tv = ds[td]
            dates = nc.num2date(tv[:], tv.units, getattr(tv, "calendar", "standard"),
                                only_use_cftime_datetimes=False)
            days = complete_days(url, dates, region)
            timestamps = [d.isoformat() + "Z" for d in dates]
            run = run_time(url)
            if station_metadata and station_metadata.is_file() and station_output:
                try:
                    stations = station_coordinates(json.loads(station_metadata.read_text()))
                    mask_name = "source-mask.json" if region == "regional" else "source-mask-europe.json"
                    mask_path = Path(__file__).resolve().parents[1] / mask_name
                    mask = json.loads(mask_path.read_text()) if mask_path.exists() else None
                    vintage = sample_silam(ds, region, url, stations, timestamps, projection, x, y,
                                           source_mask=mask)
                    json_gzip(station_output / f"{region}.json.gz", vintage)
                except Exception as error:
                    print(f"::warning::Station {region} pollen extraction failed: {error}", flush=True)

            # Keep the existing daily NetCDF weather summaries and forecast weather
            # inputs. No hourly full-grid weather tiles are exported to Pages.
            if forecast_weather_dest is not None:
                for offset, (day, _, _) in enumerate(days):
                    weather_file = daily_weather(ds, region, url, forecast_weather_dest / region,
                                                 td, yd, xd, dates, projection, day_offset=offset)
                    if offset == 0 and weather_dest is not None:
                        weather_dest.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(weather_file, weather_dest / weather_file.name)
            elif weather_dest is not None:
                daily_weather(ds, region, url, weather_dest, td, yd, xd, dates, projection)

            units = {}
            days_meta = []
            sizes = []
            ranges = {name: [float("inf"), float("-inf")] for name in FIELDS}
            source_units = {}
            for prefix, field_name in zip(("cnc_", "heatsum_", "poll_left_"), FIELDS):
                source_units[field_name] = getattr(ds[prefix + "POLLEN_" + TAXA[0]], "units", "")
            for day, first, stop in days:
                date = day.strftime("%Y-%m-%d")
                day_tiles = 0
                day_bytes = 0
                day_ranges = {name: [float("inf"), float("-inf")] for name in FIELDS}
                for taxon in TAXA:
                    day_slice = slice(first, stop)
                    concentration, _ = variable_array(ds, "cnc_", taxon, td, yd, xd, day_slice)
                    heat, _ = variable_array(ds, "heatsum_", taxon, td, yd, xd, day_slice)
                    left, _ = variable_array(ds, "poll_left_", taxon, td, yd, xd, day_slice)
                    aggregated = aggregate_day(concentration, heat, left)
                    for i, field_name in enumerate(FIELDS):
                        valid = aggregated[i][np.isfinite(aggregated[i])]
                        if valid.size:
                            day_ranges[field_name][0] = min(day_ranges[field_name][0], float(valid.min()))
                            day_ranges[field_name][1] = max(day_ranges[field_name][1], float(valid.max()))
                            ranges[field_name][0] = min(ranges[field_name][0], float(valid.min()))
                            ranges[field_name][1] = max(ranges[field_name][1], float(valid.max()))
                    count, compressed, tile_sizes = write_daily_tiles(dest, date, taxon, aggregated)
                    day_tiles += count
                    day_bytes += compressed
                    sizes.extend(tile_sizes)
                day_ranges = {name:(bounds if np.isfinite(bounds).all() else [None, None])
                              for name,bounds in day_ranges.items()}
                days_meta.append(dict(date=date, model_run_utc=run.isoformat(),
                                      forecast_hour_start=first + 1, forecast_hour_end=stop,
                                      tile_count=day_tiles, compressed_bytes=day_bytes,
                                      ranges=day_ranges))
                print(f"Daily SILAM {region} {date}: {day_tiles} Float32 gzip tiles, "
                      f"{day_bytes:,} bytes", flush=True)

            units.update(source_units)
            for key, value in ranges.items():
                if not np.isfinite(value).all():
                    raise ValueError(f"No valid daily values for {key}")
            tile_count = sum(day["tile_count"] for day in days_meta)
            meta = dict(format="silam-daily-f32-gzip-v1", region=region, source=url,
                        model_run_utc=run.isoformat(), generated=datetime.now(timezone.utc).isoformat(),
                        nx=nx, ny=ny, x0=float(x[0]), y0=float(y[0]), dx=float(dx), dy=float(dy),
                        projection=projection, tile_size=TILE, variables=list(FIELDS), taxa=list(TAXA),
                        units=units, ranges=ranges, days=days_meta,
                        aggregation={
                            "cnc_mean": "arithmetic mean of finite hourly values at endpoints +1 through +24; missing hours omitted; all-missing cells remain missing",
                            "heatsum_eod": "state value at endpoint +24; not summed",
                            "poll_left_eod": "state fraction at endpoint +24; not summed",
                            "missing_values": "Float32 NaN means missing; exact zero is retained",
                            "daily_label": "UTC date identified by the 00 UTC model run; endpoints +1 through +24",
                        },
                        download_bytes=download_bytes, download_seconds=round(download_seconds, 2),
                        compressed_bytes=sum(sizes), tile_count=tile_count,
                        median_tile_bytes=int(np.median(sizes)), max_tile_bytes=max(sizes))
            (dest / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
            print(json.dumps({k: v for k, v in meta.items() if k != "days"}, indent=2), flush=True)
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", choices=EXPECTED, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--dest", type=Path, required=True)
    parser.add_argument("--weather-dest", type=Path)
    parser.add_argument("--forecast-weather-dest", type=Path)
    parser.add_argument("--station-metadata", type=Path)
    parser.add_argument("--station-output", type=Path)
    args = parser.parse_args()
    export(args.region, args.work, args.dest, args.weather_dest, args.forecast_weather_dest,
           args.station_metadata, args.station_output)
