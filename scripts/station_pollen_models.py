"""Preserve station pollen model vintages and project them onto the Pages timeline."""

import argparse
import gzip
import hashlib
import json
import math
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from station_pollen import write_json
from station_weather import request

API = "https://air-quality-api.open-meteo.com/v1/air-quality"
TAXA = {
    "alder": ("2a2a2a2a-2a2a-4a2a-aa2a-2a313a323236", "ALDER_m22"),
    "birch": ("2a2a2a2a-2a2a-4a2a-aa2a-2a313a323332", "BIRCH_m22"),
    "hazel": ("2a2a2a2a-2a2a-4a2a-aa2a-2a313a323233", "HAZEL_m23"),
    "grass": ("2a2a2a2a-2a2a-4a2a-aa2a-2a313a323433", "GRASS_m32"),
    "mugwort": ("2a2a2a2a-2a2a-4a2a-aa2a-2a313a323530", "MUGWORT_m18"),
    "ragweed": ("2a2a2a2a-2a2a-4a2a-aa2a-2a313a323533", "RAGWEED_m18"),
    "olive": (None, "OLIVE_m20"),
}
SOURCES = {"regional": "SILAM Northern Europe", "europe": "SILAM Europe", "cams": "CAMS Europe"}
UNITS = "grains/m³"


def utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def json_gzip(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with gzip.open(temporary, "wt", encoding="utf-8", compresslevel=6) as file:
        json.dump(value, file, ensure_ascii=False, separators=(",", ":"), allow_nan=False, sort_keys=True)
    os.replace(temporary, path)


def read_gzip(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


def station_coordinates(metadata):
    return {key: (value["latitude"], value["longitude"]) for key, value in metadata["stations"].items()
            if isinstance(value["latitude"], (int, float)) and isinstance(value["longitude"], (int, float))}


def finite(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def rotated(lat, lon, pole, central_lon):
    a, b, p = map(math.radians, (lon - central_lon, lat, pole))
    x = math.atan2(math.cos(b) * math.sin(a), math.cos(p) * math.sin(b) + math.sin(p) * math.cos(b) * math.cos(a))
    y = math.asin(max(-1, min(1, math.sin(p) * math.sin(b) - math.cos(p) * math.cos(b) * math.cos(a))))
    return math.degrees(x), math.degrees(y)


def grid_point(x, y, lon, lat):
    import numpy as np
    # Match the map's linear axis convention and tolerance at the outer centres.
    ij = [(v - a[0]) * (len(a) - 1) / (a[-1] - a[0]) for a, v in ((x, lon), (y, lat))]
    if any(v < -1e-5 or v > len(a) - 1 + 1e-5 for a, v in zip((x, y), ij)):
        return None
    i, j = (float(np.clip(v, 0, len(a) - 1)) for a, v in zip((x, y), ij))
    xi, yi = min(int(i), len(x)-2), min(int(j), len(y)-2)
    u, v = i-xi, j-yi
    return xi, yi, np.array([[(1-v)*(1-u), (1-v)*u], [v*(1-u), v*u]])


def sample_silam(ds, region, url, stations, times, projection, x, y, retrieved=None):
    import numpy as np
    start = utc(ds.getncattr("_CoordinateModelRunDate"))
    if start != utc(ds.getncattr("SIMULATION_START_DATE")):
        raise ValueError("SILAM run metadata disagree")
    url_stamp = url.rsplit("_", 1)[-1].split(".")[0]
    if url_stamp.isdecimal() and start.strftime("%Y%m%d%H") != url_stamp:
        raise ValueError("SILAM source filename disagrees with run metadata")
    if len(times) != {"regional": 48, "europe": 120}[region] or any(
        utc(time) != start + timedelta(hours=i+1) for i, time in enumerate(times)
    ):
        raise ValueError("SILAM forecast hours do not match the run")
    heights = np.flatnonzero(np.asarray(ds["height"][:]) == 12.5)
    if len(heights) != 1 or ds["height"].units != "m":
        raise ValueError("No unique SILAM 12.5 m concentration level")
    sampled = {}
    detail = {}
    points = {}
    for station, coords in stations.items():
        lon, lat = rotated(*coords, projection["pole"], projection["centralLon"])
        point = grid_point(x, y, lon, lat)
        if point is None:
            continue
        i,j,weights = point
        points[station] = (i,j,weights,weights>0)
        detail[station] = {"requested": coords, "rotated": [lon,lat], "lowerCell": [i,j]}
        sampled[station] = {}
    for taxon, (_, field) in TAXA.items():
        name = "cnc_POLLEN_" + field
        if name not in ds.variables:
            continue
        variable = ds[name]
        if (variable.dimensions != ("time", "height", "rlat", "rlon") or variable.units != "number/m3"
                or variable.cell_methods != "time: mean"):
            raise ValueError(f"Unexpected SILAM field {name}")
        for station in points:
            sampled[station][taxon] = []
        # The file stores one compressed horizontal plane per hour; read each once.
        for first in range(0,len(times),8):
            plane = np.ma.asarray(variable[first:first+8,int(heights[0]),:,:],dtype=float).filled(np.nan)
            for station,(i,j,weights,needed) in points.items():
                stencil = plane[:,j:j+2,i:i+2][:,needed]
                valid = np.all(np.isfinite(stencil) & (stencil>=0),axis=1)
                values = np.sum(stencil * weights[needed],axis=1)
                sampled[station][taxon].extend(float(a) if ok else None for a,ok in zip(values,valid))
    return {"schema": 1, "source": region, "issuedAt": start.isoformat(),
            "retrievedAt": (retrieved or datetime.now(timezone.utc)).isoformat(), "units": UNITS,
            "model": ds.source, "endpoint": url, "heightM": 12.5, "sampling": "rotated bilinear",
            "timeConvention": "preceding one-hour mean ending at valid time",
            "positions": detail, "times": times, "stations": sampled,
            "taxa": {taxon: value[0] for taxon,value in TAXA.items()}}


def cams_batch(stations, fetch=request, now=None):
    now = now or datetime.now(timezone.utc)
    taxa = [taxon for taxon in TAXA if taxon != "hazel"]
    names = {taxon: taxon + "_pollen" for taxon in taxa}
    params = {"latitude": ",".join(str(coords[0]) for _,coords in stations),
              "longitude": ",".join(str(coords[1]) for _,coords in stations),
              "domains": "cams_europe", "forecast_days": 7, "timezone": "GMT",
              "hourly": ",".join(names.values())}
    answer = fetch(API, params)
    sites = answer if isinstance(answer, list) else [answer]
    if len(sites) != len(stations):
        raise ValueError("CAMS returned a partial location batch")
    series, positions = {}, {}
    times = None
    for (station, coords), site in zip(stations, sites):
        h = site["hourly"]
        axis = [datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in h["time"]]
        expected = [datetime.combine(now.date(), datetime.min.time(), timezone.utc) + timedelta(hours=i)
                    for i in range(168)]
        if (site["utc_offset_seconds"] != 0 or axis != expected
                or abs(site["latitude"] - coords[0]) > 0.15 or abs(site["longitude"] - coords[1]) > 0.15):
            raise ValueError(f"Unexpected CAMS time axis or grid coordinates for {station}")
        times = [t.isoformat() for t in axis]
        positions[station] = {"requested": coords, "gridPoint": [site["latitude"], site["longitude"]]}
        series[station] = {}
        for taxon, name in names.items():
            values = h.get(name)
            if values is None:
                continue
            if (len(values) != len(axis) or site["hourly_units"].get(name) != UNITS
                    or any(v is not None and not finite(v) for v in values)):
                raise ValueError(f"Unexpected CAMS field {name} for {station}")
            series[station][taxon] = values
    return times, positions, series


def cams_request(endpoint, params):
    return request(endpoint, params, timeout=18, attempts=2)


def collect_cams(stations, fetch=cams_request, clock=lambda: datetime.now(timezone.utc)):
    series, positions = {}, {}
    times = None
    now = clock()
    for i in range(0,len(stations), 5):
        try:
            axis, places, values = cams_batch(list(stations.items())[i:i+5], fetch, now)
            if times and axis != times:
                raise ValueError("CAMS batches span different dates")
        except (OSError, KeyError, TypeError, ValueError) as error:
            print(f"CAMS batch {i//5+1} failed: {error}", flush=True)
            continue
        times = axis
        stamp = clock().isoformat()
        for place in places.values():
            place["retrievedAt"] = stamp
        positions.update(places)
        series.update(values)
    if not series:
        raise ValueError("No complete CAMS station batch")
    return {"schema": 1, "source": "cams", "model": "CAMS Europe via Open-Meteo",
            "issuedAt": None, "retrievedAt": clock().isoformat(), "units": UNITS,
            "endpoint": API, "sampling": "Open-Meteo CAMS Europe point", "timeConvention": "hourly valid timestamp",
            "positions": positions, "times": times, "stations": series,
            "taxa": {taxon: value[0] for taxon,value in TAXA.items() if taxon != "hazel"}}


def asset_name(vintage):
    # For CAMS a different retrieval is a new vintage unless an issuance is known.
    stamp = utc(vintage["issuedAt"] or vintage["retrievedAt"]).strftime("%Y%m%dT%H%M%SZ")
    payload = {key: value for key,value in vintage.items() if key != "retrievedAt" or not vintage["issuedAt"]}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:20]
    return f'{vintage["source"]}-{stamp}-{digest}.json.gz'


def upload_vintage(path, tag, title, notes):
    args = ["gh", "release"]
    info = subprocess.run([*args, "view", tag, "--json", "assets"], capture_output=True, text=True)
    if info.returncode:
        if "release not found" not in info.stderr.lower():
            raise OSError(info.stderr.strip())
        subprocess.run([*args, "create", tag, "--latest=false", "--title", title, "--notes", notes,
                        "--target", os.environ["GITHUB_SHA"]], check=True)
    elif any(a["name"] == path.name and a["state"] == "uploaded" for a in json.loads(info.stdout)["assets"]):
        return
    subprocess.run([*args, "upload", tag, str(path)], check=True)


def ingest(state, vintage):
    source = vintage["source"]
    issued = vintage["issuedAt"]
    times = [utc(t) for t in vintage["times"]]
    if not any(finite(value) for site in vintage["stations"].values() for values in site.values() for value in values):
        print(f"{source}: no finite values returned", flush=True)
    for station, fields in vintage["stations"].items():
        retrieved = vintage.get("positions",{}).get(station,{}).get("retrievedAt",vintage["retrievedAt"])
        known = utc(issued or retrieved)
        stamp = [issued,retrieved]
        for taxon, values in fields.items():
            key = vintage["taxa"].get(taxon)
            if not key:
                continue
            for time, value in zip(times,values):
                # Before retrieval/issuance we cannot verify it was a forecast for that hour.
                if not finite(value) or time < known:
                    continue
                rows = (state.setdefault(str(time.year), {}).setdefault(station, {})
                        .setdefault(key, {}).setdefault(source, {}))
                previous, latest = rows.setdefault(time.isoformat(), [None,None])
                row = [value, *stamp]
                if time - known <= timedelta(hours=24) and (
                    previous is None or known < utc(previous[1] or previous[2])
                ):
                    previous = row
                if latest is None or known > utc(latest[1] or latest[2]) or (
                    known == utc(latest[1] or latest[2]) and utc(retrieved) >= utc(latest[2])
                ):
                    latest = row
                rows[time.isoformat()] = [previous,latest]


def publish(state, dest, now):
    years = {}
    for year, sites in state.items():
        for station, taxa in sites.items():
            vintages, index, series = [], {}, {}
            for taxon, sources in taxa.items():
                for source, rows in sources.items():
                    result = []
                    for time, (first, latest) in sorted(rows.items()):
                        # Prefer earliest issued within the first-day window once the hour has passed.
                        row = first if utc(time) < now else latest
                        if row is None:
                            continue
                        value, *stamp = row
                        key = tuple(stamp)
                        if key not in index:
                            index[key] = len(vintages)
                            vintages.append(stamp)
                        offset = int((utc(time) - datetime(int(year),1,1,tzinfo=timezone.utc)).total_seconds() // 3600)
                        result.append([offset,value,index[key]])
                    if result:
                        series.setdefault(taxon, {})[source] = result
            if series:
                years.setdefault(year, []).append(station)
                write_json(dest/year/station/"pollen-models.json", {"schema": 1, "year": int(year),
                           "regionId": station, "vintages": vintages, "series": series})
    write_json(dest/"pollen-models-metadata.json", {"schema": 1, "years": years, "sources": SOURCES,
               "units": UNITS, "selectedAt": now.isoformat()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--site", required=True, type=Path)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--stations", type=Path)
    parser.add_argument("--publish-only", action="store_true")
    parser.add_argument("--write-releases", action="store_true")
    args = parser.parse_args()
    state = read_gzip(args.archive)["years"] if args.archive.exists() else {}
    if args.publish_only and not args.archive.exists():
        return 1
    if not args.publish_only:
        metadata = json.loads(args.stations.read_text())
        paths = sorted(args.inputs.glob("*.json.gz"))
        def persist(vintage):
            if args.write_releases:
                path = args.inputs/"assets"/asset_name(vintage)
                json_gzip(path, vintage)
                month = utc(vintage["issuedAt"] or vintage["retrievedAt"]).strftime("%Y-%m")
                try:
                    upload_vintage(path, f"station-pollen-model-{month}", f"Station pollen forecasts {month}",
                                   "Immutable station forecast vintages. FMI SILAM and CAMS Europe via Open-Meteo. "
                                   "CAMS issue time is unavailable. See docs/station-pollen-models.md for attribution.")
                except (OSError,subprocess.CalledProcessError) as error:
                    print(f"Could not archive {path.name}: {error}", flush=True)
                    return
            ingest(state, vintage)

        for path in paths:
            try:
                persist(read_gzip(path))
            except (OSError,ValueError,KeyError) as error:
                print(f"Could not import {path.name}: {error}",flush=True)
        try:
            persist(collect_cams(station_coordinates(metadata)))
        except ValueError as error:
            print(f"CAMS unavailable: {error}", flush=True)
        if not state:
            return 1
        json_gzip(args.archive, {"schema": 1, "years": state})
    publish(state, args.site, datetime.now(timezone.utc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
