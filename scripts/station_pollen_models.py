"""Preserve station pollen model vintages and project them onto the Pages timeline."""

import argparse
import base64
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
PHENOLOGY = {"heatSum": ("heatsum", "deg_time"), "pollenLeft": ("poll_left", "1")}
# Allow the rounding margin of native float fields; display as a bounded percentage.
FRACTION_LIMIT = 1 + 1e-6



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


def mask_evidence(mask, region, projection, x, y, field, points):
    """Use the map's static source evidence only when its grid matches this run."""
    import numpy as np
    if not mask or not points:
        return {}
    shape = (len(y), len(x))
    geometry = [x[0], y[0], (x[-1] - x[0])/(len(x)-1), (y[-1] - y[0])/(len(y)-1)]
    # The original Northern Europe mask predates explicit projection metadata.
    legacy = {"pole": 26.7, "centralLon": 15} if region == "regional" else {}
    mask_projection = mask.get("projection", legacy)
    if (mask.get("encoding") != "2-bit little-endian, row-major y,x; 0=zero, 1=positive, 2=missing"
            or f"/silam_{region}_pollen_v6_1/" not in mask.get("dataset","")
            or mask.get("region",region) != region or (mask["ny"], mask["nx"]) != shape
            or not np.allclose([mask_projection.get(k,float("nan")) for k in ("pole","centralLon")],
                               [projection[k] for k in ("pole","centralLon")],atol=1e-5,rtol=0)
            or not np.allclose(
                [mask[key] for key in ("x0","y0","dx","dy")], geometry, atol=1e-6, rtol=0)):
        return {}
    data = mask["taxa"].get(field)
    if not data:
        return {}
    packed = np.frombuffer(base64.b64decode(data["data"]),dtype=np.uint8)
    if len(packed) != (len(x)*len(y)+3)//4:
        return {}
    out = {}
    for station,(i,j,weights) in points.items():
        indexes = (np.array([[j,j],[j+1,j+1]]) * len(x) + np.array([[i,i+1],[i,i+1]]))[weights>0]
        out[station] = (packed[indexes//4] >> (2*(indexes%4)) & 3) == 1
    return out


def sample_field(variable, points, count, level=None, upper=None, evidence=None):
    """Read each compressed plane once and keep native numeric precision."""
    import numpy as np
    values = {station: [] for station in points}
    for first in range(0,count,8):
        slabs = (slice(first,first+8),) + (() if level is None else (level,))
        plane = np.ma.asarray(variable[slabs],dtype=float).filled(np.nan)
        for station,(i,j,weights) in points.items():
            needed = weights > 0
            stencil = plane[:,j:j+2,i:i+2][:,needed]
            good = np.isfinite(stencil) & (stencil >= 0)
            if upper is not None:
                good &= stencil <= upper
            if evidence is not None:
                evidence[station] |= np.any(good & (stencil > 0),axis=0)
            samples = np.sum(stencil * weights[needed],axis=1)
            values[station].extend(float(a) if ok else None for a,ok in zip(samples,np.all(good,axis=1)))
    return values


def sample_silam(ds, region, url, stations, times, projection, x, y, retrieved=None, source_mask=None):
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
        points[station] = (i,j,weights)
        detail[station] = {"requested": coords, "rotated": [lon,lat], "lowerCell": [i,j]}
        sampled[station] = {}
    phenology = {station: {} for station in points}
    support = {station: {} for station in points}
    field_metadata = {}
    source_mask_used = False
    for taxon, (_, field) in TAXA.items():
        concentration = "cnc_POLLEN_" + field
        if concentration in ds.variables:
            variable = ds[concentration]
            if (variable.dimensions != ("time", "height", "rlat", "rlon") or variable.units != "number/m3"
                    or variable.cell_methods != "time: mean"):
                raise ValueError(f"Unexpected SILAM field {concentration}")
            result = sample_field(variable,points,len(times),level=int(heights[0]))
            for station in points:
                sampled[station][taxon] = result[station]
        evidence = mask_evidence(source_mask,region,projection,x,y,field,points)
        source_mask_used |= bool(evidence)
        for station,(_,_,weights) in points.items():
            evidence.setdefault(station,np.zeros(np.count_nonzero(weights),dtype=bool))
        for key,(prefix,units) in PHENOLOGY.items():
            name = prefix + "_POLLEN_" + field
            if name not in ds.variables:
                continue
            variable = ds[name]
            if (variable.dimensions != ("time","rlat","rlon") or variable.units != units
                    or getattr(variable,"cell_methods",None) != "time: mean"
                    or getattr(variable,"grid_mapping",None) != "rp"):
                print(f"{region}: skipping incompatible phenology field {name}",flush=True)
                continue
            left = key == "pollenLeft"
            result = sample_field(variable,points,len(times),upper=FRACTION_LIMIT if left else None,
                                  evidence=evidence if left else None)
            field_metadata.setdefault(taxon,{})[key] = {
                "variable": name, "units": units, "dimensions": list(variable.dimensions),
                "cellMethods": variable.cell_methods, "timeConvention": "one-hour mean ending at valid time",
                "validRange": [0,1] if left else [0,None],
            }
            for station in points:
                phenology[station].setdefault(taxon,{})[key] = result[station]
        for station,positive in evidence.items():
            support[station][taxon] = bool(positive.all())
    return {"schema": 1, "source": region, "issuedAt": start.isoformat(),
            "retrievedAt": (retrieved or datetime.now(timezone.utc)).isoformat(), "units": UNITS,
            "model": ds.source, "endpoint": url, "heightM": 12.5, "sampling": "rotated bilinear",
            "timeConvention": "preceding one-hour mean ending at valid time",
            "positions": detail, "times": times, "stations": sampled,
            "phenology": phenology, "phenologyFields": field_metadata, "phenologySupport": support,
            "supportMethod": "all positive-weight corners evidenced by positive run pollen-left or matching map mask",
            "sourceMaskTime": source_mask.get("timestamp") if source_mask_used else None,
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


def update_index(index, times, values, maximum, known, stamp):
    for timestamp, value in zip(times,values):
        # Before retrieval/issuance we cannot verify it was a forecast for that hour.
        if not finite(value) or (maximum is not None and value > maximum) or timestamp < known:
            continue
        rows = index(timestamp)
        key = timestamp.isoformat()
        previous, latest = rows.setdefault(key, [None,None])
        row = [value,*stamp]
        if timestamp - known <= timedelta(hours=24) and (
            previous is None or known < utc(previous[1] or previous[2])
        ):
            previous = row
        if latest is None or known > utc(latest[1] or latest[2]) or (
            known == utc(latest[1] or latest[2]) and utc(stamp[1]) >= utc(latest[2])
        ):
            latest = row
        rows[key] = [previous,latest]


def ingest(state, vintage, phenology_index=None):
    source = vintage["source"]
    issued = vintage["issuedAt"]
    times = [utc(t) for t in vintage["times"]]
    if not any(finite(value) for site in vintage["stations"].values() for values in site.values() for value in values):
        print(f"{source}: no finite values returned", flush=True)
    for station in dict.fromkeys([*vintage["stations"], *vintage.get("phenology",{})]):
        retrieved = vintage.get("positions",{}).get(station,{}).get("retrievedAt",vintage["retrievedAt"])
        known = utc(issued or retrieved)
        stamp = [issued,retrieved]
        for taxon, values in vintage["stations"].get(station,{}).items():
            key = vintage["taxa"].get(taxon)
            if key:
                update_index(lambda t: state.setdefault(str(t.year),{}).setdefault(station,{})
                             .setdefault(key,{}).setdefault(source,{}),
                             times,values,None,known,stamp)
        if phenology_index is None or source not in ("regional","europe"):
            continue
        for taxon, fields in vintage.get("phenology",{}).get(station,{}).items():
            key = vintage["taxa"].get(taxon)
            supported = vintage.get("phenologySupport",{}).get(station,{}).get(taxon)
            if not key or not supported:
                continue
            for field,values in fields.items():
                if field in PHENOLOGY:
                    update_index(lambda t: phenology_index.setdefault(str(t.year),{}).setdefault(station,{})
                                 .setdefault(key,{}).setdefault(field,{}).setdefault(source,{}),
                                 times,values,FRACTION_LIMIT if field == "pollenLeft" else None,known,stamp)


def publish(state, dest, now, phenology_index=None):
    phenology_index = phenology_index or {}
    years = {}

    def series_from(sites):
        series = {}
        for taxon,sources in sites.items():
            for source,rows in sources.items():
                result = []
                for timestamp,(first,latest) in sorted(rows.items()):
                    time = utc(timestamp)
                    # Preserve the existing first-day policy for past hours.
                    row = first if time < now else latest
                    if row is None:
                        continue
                    value,*stamp = row
                    key = tuple(stamp)
                    if key not in index:
                        index[key] = len(vintages)
                        vintages.append(stamp)
                    offset = int((time-epoch).total_seconds() // 3600)
                    result.append([offset,value,index[key]])
                if result:
                    series.setdefault(taxon,{})[source] = result
        return series

    for year in dict.fromkeys([*state, *phenology_index]):
        epoch = datetime(int(year),1,1,tzinfo=timezone.utc)
        sites, states = state.get(year,{}),phenology_index.get(year,{})
        for station in dict.fromkeys([*sites,*states]):
            vintages,index = [],{}
            series = series_from(sites.get(station,{}))
            phenology = {}
            for field in PHENOLOGY:
                for taxon,sources in series_from({taxon: fields[field] for taxon,fields in states.get(station,{}).items()
                                                  if field in fields}).items():
                    phenology.setdefault(taxon,{})[field] = sources
            if series or phenology:
                years.setdefault(year,[]).append(station)
                write_json(dest/year/station/"pollen-models.json", {"schema": 1, "year": int(year),
                           "regionId": station, "vintages": vintages, "series": series, "phenology": phenology})
    write_json(dest/"pollen-models-metadata.json", {"schema": 1, "years": years, "sources": SOURCES,
               "units": UNITS, "selectedAt": now.isoformat(),
               "phenologyUnits": {key: units for key,(_,units) in PHENOLOGY.items()}})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--site", required=True, type=Path)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--stations", type=Path)
    parser.add_argument("--publish-only", action="store_true")
    parser.add_argument("--write-releases", action="store_true")
    args = parser.parse_args()
    snapshot = read_gzip(args.archive) if args.archive.exists() else {}
    state = snapshot.get("years",{})
    phenology_index = snapshot.get("phenologyYears",{})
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
            ingest(state, vintage, phenology_index)

        for path in paths:
            try:
                persist(read_gzip(path))
            except (OSError,ValueError,KeyError) as error:
                print(f"Could not import {path.name}: {error}",flush=True)
        try:
            persist(collect_cams(station_coordinates(metadata)))
        except ValueError as error:
            print(f"CAMS unavailable: {error}", flush=True)
        if not state and not phenology_index:
            return 1
        json_gzip(args.archive, {"schema": 1, "years": state, "phenologyYears": phenology_index})
    publish(state, args.site, datetime.now(timezone.utc), phenology_index)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
