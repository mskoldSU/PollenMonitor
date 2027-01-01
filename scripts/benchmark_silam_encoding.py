"""Compare lossless and quantized display tiles from local native SILAM NetCDF runs.

This benchmark does not change production encoding. Each run is streamed a tile
at a time, and only the JSON summary and optional small browser fixtures persist.
"""
import argparse
from datetime import date
import gzip
import json
import math
from pathlib import Path
import shutil
import tempfile
import time

import netCDF4 as nc
import numpy as np

from benchmark_silam import TAXA

REGIONS = ("regional", "europe")
FIELDS = ("concentration", "heatSum", "pollenLeft")
PREFIX = {"concentration": "cnc_", "heatSum": "heatsum_", "pollenLeft": "poll_left_"}
UNIT_TARGETS = {
    "concentration": ("number/m3", "grains m-3", "grains/m3", "grains/m^3"),
    "heatSum": ("deg_time", "degree days", "deg time"),
    "pollenLeft": ("1", "fraction", "", "0..1", "0-1"),
}
THRESHOLDS = {taxon: [10, 100, 1000, 15000] for taxon in TAXA}
LINEAR_FLOOR = 0.1
LINEAR_STEP = 0.0001
LOG_STEP = math.log1p(0.02)
LOG_LOW_MAX = round(LINEAR_FLOOR / LINEAR_STEP)
LOG_MISSING = 65535
HEAT_MISSING = 65535
LEFT8_MISSING = 255
LEFT16_MISSING = 65535
MAX_CODE = 65534
COMBINATIONS = {
    "float32": {field: "float32" for field in FIELDS},
    "float32-2sig": {field: "float32-2sig" for field in FIELDS},
    "log16-heat16-left8": {"concentration": "log16", "heatSum": "heat16", "pollenLeft": "left8"},
    "log16-heat16-left16": {"concentration": "log16", "heatSum": "heat16", "pollenLeft": "left16"},
}
FIELD_CODECS = {
    "concentration": ("float32-2sig", "log16"),
    "heatSum": ("float32-2sig", "heat16"),
    "pollenLeft": ("float32-2sig", "left8", "left16"),
}


def encode_field(field, values, codec, heat_scale):
    """Return little-endian wire bytes, decoded values, and edge-case counts."""
    source = np.asarray(values, dtype=np.float32)
    valid = np.isfinite(source)
    clipped = {"underflow": 0, "clipped_low": 0, "clipped_high": 0}
    if codec == "float32":
        encoded = np.ascontiguousarray(source, dtype="<f4")
    elif codec == "float32-2sig":
        encoded = source.copy()
        nonzero = valid & (source != 0)
        with np.errstate(over="ignore", under="ignore", invalid="ignore", divide="ignore"):
            exponent = np.floor(np.log10(np.abs(source[nonzero])))
            unit = np.power(10.0, exponent - 1)
            encoded[nonzero] = (np.round(source[nonzero] / unit) * unit).astype(np.float32)
        encoded = np.ascontiguousarray(encoded, dtype="<f4")
    elif codec == "log16":
        clipped["clipped_low"] = int(np.count_nonzero(valid & (source < 0)))
        positive = valid & (source > 0)
        clipped["underflow"] = 0  # positive values always receive a nonzero low-range code
        clipped["below_linear_resolution"] = int(np.count_nonzero(positive & (source < LINEAR_STEP / 2)))
        data = np.full(source.shape, LOG_MISSING, dtype="<u2")
        data[valid & (source <= 0)] = 0
        low = valid & (source > 0) & (source <= LINEAR_FLOOR)
        data[low] = np.rint(source[low] / LINEAR_STEP).clip(1, LOG_LOW_MAX).astype("<u2")
        high = valid & (source > LINEAR_FLOOR)
        high_codes = LOG_LOW_MAX + np.rint(np.log(source[high] / LINEAR_FLOOR) / LOG_STEP)
        clipped["clipped_high"] = int(np.count_nonzero(high_codes > MAX_CODE))
        data[high] = high_codes.clip(LOG_LOW_MAX, MAX_CODE).astype("<u2")
        encoded = np.ascontiguousarray(data, dtype="<u2")
    elif codec == "heat16":
        clipped["clipped_low"] = int(np.count_nonzero(valid & (source < 0)))
        data = np.full(source.shape, HEAT_MISSING, dtype="<u2")
        scaled = np.rint(source[valid] * heat_scale)
        clipped["clipped_high"] = int(np.count_nonzero(scaled > MAX_CODE))
        data[valid] = scaled.clip(0, MAX_CODE).astype("<u2")
        encoded = np.ascontiguousarray(data, dtype="<u2")
    elif codec == "left8":
        clipped["clipped_low"] = int(np.count_nonzero(valid & (source < 0)))
        clipped["clipped_high"] = int(np.count_nonzero(valid & (source > 1)))
        data = np.full(source.shape, LEFT8_MISSING, dtype="u1")
        data[valid] = np.rint(source[valid].clip(0, 1) * 254).astype("u1")
        encoded = np.ascontiguousarray(data)
    elif codec == "left16":
        clipped["clipped_low"] = int(np.count_nonzero(valid & (source < 0)))
        clipped["clipped_high"] = int(np.count_nonzero(valid & (source > 1)))
        data = np.full(source.shape, LEFT16_MISSING, dtype="<u2")
        data[valid] = np.rint(source[valid].clip(0, 1) * MAX_CODE).astype("<u2")
        encoded = np.ascontiguousarray(data, dtype="<u2")
    else:
        raise ValueError(f"Unknown codec {codec}")
    return encoded.tobytes(), decode_field(field, encoded, codec, heat_scale), clipped


def decode_field(field, encoded, codec, heat_scale):
    values = np.asarray(encoded)
    if codec in ("float32", "float32-2sig"):
        return np.asarray(values, dtype=np.float32)
    if codec == "log16":
        data = values.astype(np.float32)
        missing = values == LOG_MISSING
        low = (values > 0) & (values <= LOG_LOW_MAX)
        high = (values > LOG_LOW_MAX) & ~missing
        data[low] *= LINEAR_STEP
        data[high] = (LINEAR_FLOOR * np.exp((values[high].astype(np.float64) - LOG_LOW_MAX) * LOG_STEP)).astype(np.float32)
        data[missing] = np.nan
        return data
    if codec == "heat16":
        data = values.astype(np.float32) / heat_scale
        data[values == HEAT_MISSING] = np.nan
        return data
    if codec == "left8":
        data = values.astype(np.float32) / 254
        data[values == LEFT8_MISSING] = np.nan
        return data
    if codec == "left16":
        data = values.astype(np.float32) / MAX_CODE
        data[values == LEFT16_MISSING] = np.nan
        return data
    raise ValueError(f"Unknown codec {codec}")


class ErrorStats:
    def __init__(self, relative_floor, thresholds=None):
        self.relative_floor = relative_floor
        self.thresholds = thresholds
        self.count = 0
        self.missing_count = 0
        self.max_abs = 0.0
        self.max_rel = 0.0
        self.abs_sample = []
        self.rel_sample = []
        self.crossings = 0
        self.crossing_denominator = 0
        self.interpolation_count = 0
        self.interpolation_max_abs = 0.0
        self.interpolation_max_rel = 0.0
        self.interpolation_abs_sample = []
        self.interpolation_rel_sample = []

    def update(self, source, decoded, *, interpolation=False):
        source = np.asarray(source, dtype=np.float32).reshape(-1)
        decoded = np.asarray(decoded, dtype=np.float32).reshape(-1)
        finite_source = np.isfinite(source)
        finite_decoded = np.isfinite(decoded)
        if not np.array_equal(finite_source, finite_decoded):
            raise AssertionError("Quantizer changed a missing-value marker")
        self.missing_count += int(np.count_nonzero(~finite_source))
        valid = finite_source
        if not np.any(valid):
            return
        a = source[valid].astype(np.float64)
        b = decoded[valid].astype(np.float64)
        error = np.abs(b-a)
        if interpolation:
            self.interpolation_count += int(a.size)
            self.interpolation_max_abs = max(self.interpolation_max_abs, float(error.max(initial=0)))
            take = np.linspace(0, error.size-1, min(512, error.size), dtype=np.int64)
            self.interpolation_abs_sample.extend(error[take].tolist())
            positive = a > self.relative_floor
            if np.any(positive):
                relative = error[positive] / a[positive]
                self.interpolation_max_rel = max(self.interpolation_max_rel, float(relative.max(initial=0)))
                take_rel = np.linspace(0, relative.size-1, min(512, relative.size), dtype=np.int64)
                self.interpolation_rel_sample.extend(relative[take_rel].tolist())
            return
        self.count += int(a.size)
        self.max_abs = max(self.max_abs, float(error.max(initial=0)))
        # A deterministic, evenly spaced sample per tile/time block estimates
        # quantiles without retaining every grid cell's residual in memory.
        take = np.linspace(0, error.size-1, min(64, error.size), dtype=np.int64)
        self.abs_sample.extend(error[take].tolist())
        positive = a > self.relative_floor
        if np.any(positive):
            relative = error[positive] / a[positive]
            self.max_rel = max(self.max_rel, float(relative.max(initial=0)))
            take_rel = np.linspace(0, relative.size-1, min(64, relative.size), dtype=np.int64)
            self.rel_sample.extend(relative[take_rel].tolist())
        if self.thresholds is not None:
            finite_dec = b
            original_class = np.searchsorted(self.thresholds, a, side="left") + 1
            encoded_class = np.searchsorted(self.thresholds, finite_dec, side="left") + 1
            original_class[a == 0] = 0
            encoded_class[finite_dec == 0] = 0
            self.crossings += int(np.count_nonzero(original_class != encoded_class))
            self.crossing_denominator += int(a.size)

    def report(self):
        q = lambda values,p: (float(np.percentile(values,p)) if values else 0.0)
        return {"valid_values": self.count, "missing_values": self.missing_count,
                "max_abs": self.max_abs, "abs_p50_sample": q(self.abs_sample, 50),
                "abs_p95_sample": q(self.abs_sample, 95), "abs_p99_sample": q(self.abs_sample, 99),
                "relative_floor": self.relative_floor,
                "relative_positive_values_sampled": len(self.rel_sample),
                "max_relative": self.max_rel, "relative_p95_sample": q(self.rel_sample, 95),
                "relative_p99_sample": q(self.rel_sample, 99),
                "threshold_crossings": self.crossings,
                "threshold_crossing_rate": self.crossings / self.crossing_denominator
                if self.crossing_denominator else 0.0,
                "interpolation": {"valid_samples": self.interpolation_count,
                    "max_abs": self.interpolation_max_abs,
                    "abs_p95_sample": q(self.interpolation_abs_sample, 95),
                    "max_relative": self.interpolation_max_rel,
                    "relative_p95_sample": q(self.interpolation_rel_sample, 95)}}


def variable_array(ds, taxon, field, time_slice, ys, xs):
    name = PREFIX[field] + "POLLEN_" + taxon
    variable = ds[name]
    tdim = next(dim for dim in variable.dimensions if dim == "time")
    ydim = next(dim for dim in variable.dimensions if dim in ("rlat", "lat", "y"))
    xdim = next(dim for dim in variable.dimensions if dim in ("rlon", "lon", "x"))
    selector = []
    kept = []
    for dim in variable.dimensions:
        if dim == tdim:
            selector.append(time_slice); kept.append(dim)
        elif dim == ydim:
            selector.append(ys); kept.append(dim)
        elif dim == xdim:
            selector.append(xs); kept.append(dim)
        else:
            coordinate = ds.variables.get(dim)
            if coordinate is None or coordinate.ndim != 1:
                raise ValueError(f"Unsupported vertical dimension {dim} on {name}")
            levels = np.asarray(coordinate[:], dtype=float)
            if field == "concentration":
                index = int(np.argmin(np.abs(levels - 12.5)))
                if not np.isclose(levels[index], 12.5):
                    raise ValueError(f"No 12.5 m concentration level in {name}: {levels}")
            else:
                index = int(np.argmin(np.abs(levels)))
            selector.append(index)
    if set(kept) != {tdim, ydim, xdim}:
        raise ValueError(f"Unexpected dimensions for {name}: {variable.dimensions}")
    raw = np.ma.asarray(variable[tuple(selector)], dtype=np.float32).filled(np.nan)
    return np.transpose(raw, [kept.index(dim) for dim in (tdim, ydim, xdim)])


def heat_scales(arrays):
    result = {}
    for taxon in TAXA:
        values=arrays[taxon]["heatSum"]
        finite=values[np.isfinite(values)]
        maximum=float(finite.max()) if finite.size else 0.0
        minimum=float(finite.min()) if finite.size else 0.0
        # Prefer 0.01 deg_time precision; reduce scale only when necessary to
        # fit the full nonnegative range below the reserved uint16 sentinel.
        scale = min(100.0, MAX_CODE / maximum) if maximum > 0 else 100.0
        if minimum < 0:
            raise ValueError("Negative native heat sum")
        result[taxon] = {"max": maximum, "scale": scale, "step": 1/scale,
                         "missing_code": HEAT_MISSING}
    return result


def bilinear_samples(source, decoded, rng, points=16):
    nt, ny, nx = source.shape
    if ny < 2 or nx < 2:
        return np.empty(0, dtype=np.float32), np.empty(0, dtype=np.float32)
    count = min(points, (ny-1)*(nx-1))
    y = rng.integers(0, ny-1, count)
    x = rng.integers(0, nx-1, count)
    fy, fx = rng.random(count), rng.random(count)
    weights = ((1-fy)*(1-fx), (1-fy)*fx, fy*(1-fx), fy*fx)
    source_corners = (source[:,y,x], source[:,y,x+1], source[:,y+1,x], source[:,y+1,x+1])
    decoded_corners = (decoded[:,y,x], decoded[:,y,x+1], decoded[:,y+1,x], decoded[:,y+1,x+1])
    valid = np.ones((nt,count), dtype=bool)
    original = np.zeros((nt,count), dtype=np.float64)
    quantized = np.zeros((nt,count), dtype=np.float64)
    for weight, a, b in zip(weights, source_corners, decoded_corners):
        valid &= np.isfinite(a) & np.isfinite(b)
        original += a * weight
        quantized += b * weight
    return original[valid].astype(np.float32), quantized[valid].astype(np.float32)


def bytes_codec_map(variant):
    return COMBINATIONS[variant]


def decode_group(payload, shape_records, variant):
    raw = gzip.decompress(payload)
    offset = 0
    decoded = []
    for taxon, field, shape, heat_scale in shape_records:
        codec = COMBINATIONS[variant][field]
        dtype = {"float32": "<f4", "float32-2sig": "<f4", "log16": "<u2",
                 "heat16": "<u2", "left8": "u1", "left16": "<u2"}[codec]
        count = int(np.prod(shape))
        length = count * np.dtype(dtype).itemsize
        array = np.frombuffer(raw, dtype=dtype, count=count, offset=offset).reshape(shape)
        offset += length
        decoded.append(decode_field(field, array, codec, heat_scale))
    if offset != len(raw):
        raise ValueError(f"Decoded {offset} of {len(raw)} tile bytes")
    return decoded


def run_input(region, path, output, fixtures):
    print(f"Opening {region}: {path}", flush=True)
    scratch=Path(tempfile.mkdtemp(prefix=f"silam-{region}-"))
    result = {"region": region, "path": str(path), "layouts": {}, "variables": [],
              "heat_scales": {}, "source": {}, "timings_seconds": {}}
    with nc.Dataset(path) as ds:
        model_run = getattr(ds, "_CoordinateModelRunDate", "unknown")
        nx = len(ds.dimensions["rlon"]); ny = len(ds.dimensions["rlat"])
        first = ds["time"]
        dates = nc.num2date(first[:], first.units, getattr(first, "calendar", "standard"))
        run_day = str(model_run)[:10].replace("-", "")
        result["source"] = {"model_run": model_run,
                            "url": f"https://thredds.silam.fmi.fi/thredds/fileServer/silam_{region}_pollen_v6_1/files/SILAM-POLLEN-{region}_v6_1_{run_day}00.nc4",
                            "netcdf_source": getattr(ds, "source", None),
                            "dimensions": {"time": len(dates), "rlat": ny, "rlon": nx},
                            "first_valid": dates[0].isoformat()+"Z", "last_valid": dates[-1].isoformat()+"Z"}
        units = {}
        for taxon in TAXA:
            for field in FIELDS:
                name = PREFIX[field] + "POLLEN_" + taxon
                unit = getattr(ds[name], "units", "")
                if unit.lower() not in UNIT_TARGETS[field]:
                    raise ValueError(f"Unexpected {field} units for {region}: {unit!r}")
                units[f"{taxon}/{field}"] = unit
        result["units"] = units

        # Stage each NetCDF variable once into a temporary memmap. NetCDF files
        # are chunked by time and full grid; repeatedly requesting each tiny tile
        # would decompress the same large HDF chunks thousands of times.
        arrays={taxon:{} for taxon in TAXA}
        for taxon in TAXA:
            for field in FIELDS:
                path_mem=scratch/f"{taxon}-{field}.f32"
                mapped=np.memmap(path_mem,dtype="<f4",mode="w+",shape=(len(dates),ny,nx))
                for t0 in range(0,len(dates),12):
                    mapped[t0:t0+12]=variable_array(ds,taxon,field,slice(t0,min(t0+12,len(dates))),
                                                    slice(0,ny),slice(0,nx))
                mapped.flush()
                arrays[taxon][field]=mapped
        result["heat_scales"] = heat_scales(arrays)
        print(f"{region}: staged fields; heat scales selected; grid={ny}x{nx}, hours={len(dates)}", flush=True)

        rng = np.random.default_rng(20270101)
        metric_state = {}
        field_byte_state = {}
        field_input_state = {}
        edge_state = {}
        timing_state = {}
        layout_state = {}
        fixture_written = set()

        def metric(region_key, layout, taxon, field, codec):
            key = (layout, taxon, field, codec)
            if key not in metric_state:
                metric_state[key] = ErrorStats(0.1 if field != "pollenLeft" else 0.01,
                    THRESHOLDS[taxon] if field == "concentration" else None)
            return metric_state[key]

        def record_block(layout, side, t0, t1, y0, x0, fields_for_tile):
            # Individual field gzip bytes make the table attributable by field;
            # layout bytes below use the real, cross-field concatenated stream.
            individual = {}
            decoded_by_codec = {}
            for taxon in TAXA:
                for field in FIELDS:
                    if taxon not in fields_for_tile or field not in fields_for_tile[taxon]:
                        continue
                    values = fields_for_tile[taxon][field]
                    heat_scale = result["heat_scales"][taxon]["scale"]
                    source_bytes = values.size * 4
                    input_state=field_input_state.setdefault((layout,taxon,field),
                        {"valid":0,"missing":0,"zeros":0,"min":None,"max":None})
                    finite=values[np.isfinite(values)]
                    input_state["valid"]+=int(finite.size)
                    input_state["missing"]+=int(values.size-finite.size)
                    input_state["zeros"]+=int(np.count_nonzero(finite==0))
                    if finite.size:
                        local_min=float(finite.min()); local_max=float(finite.max())
                        input_state["min"]=local_min if input_state["min"] is None else min(input_state["min"],local_min)
                        input_state["max"]=local_max if input_state["max"] is None else max(input_state["max"],local_max)
                    codecs = ("float32",) + FIELD_CODECS[field]
                    for codec in codecs:
                        enc_bytes, decoded, edge = encode_field(field, values, codec, heat_scale)
                        tick = time.perf_counter()
                        zipped = gzip.compress(enc_bytes, compresslevel=5 if layout=="history" else 6, mtime=0)
                        enc_elapsed = time.perf_counter()-tick
                        tick = time.perf_counter()
                        unzipped = gzip.decompress(zipped)
                        array_dtype = {"float32": "<f4", "float32-2sig": "<f4", "log16": "<u2",
                                       "heat16": "<u2", "left8": "u1", "left16": "<u2"}[codec]
                        payload_array = np.frombuffer(unzipped, dtype=array_dtype).reshape(values.shape)
                        roundtrip = decode_field(field, payload_array, codec, heat_scale)
                        dec_elapsed = time.perf_counter()-tick
                        if codec != "float32":
                            stat = metric(region, layout, taxon, field, codec)
                            stat.update(values, roundtrip)
                            interp_a, interp_b = bilinear_samples(values, roundtrip, rng)
                            stat.update(interp_a, interp_b, interpolation=True)
                        if codec in ("float32", "float32-2sig"):
                            decoded_by_codec[(taxon,field,codec)] = roundtrip
                        else:
                            decoded_by_codec[(taxon,field,codec)] = roundtrip
                        field_byte_state.setdefault((layout,taxon,field,codec), [0,0.0,0.0])
                        edge_state.setdefault((layout,taxon,field,codec), {key:0 for key in edge})
                        for key,count in edge.items():
                            edge_state[(layout,taxon,field,codec)][key] += count
                        state = field_byte_state[(layout,taxon,field,codec)]
                        state[0] += len(zipped); state[1] += source_bytes
                        state[2] += enc_elapsed + dec_elapsed
                        timing_state[(layout,codec,"encode")]=timing_state.get((layout,codec,"encode"),0)+enc_elapsed
                        timing_state[(layout,codec,"decode")]=timing_state.get((layout,codec,"decode"),0)+dec_elapsed
                        individual[(taxon,field,codec)] = zipped

            for variant, codecs in COMBINATIONS.items():
                fields_ordered=[]; shape_records=[]; raw_parts=[]
                for taxon in TAXA:
                    if taxon not in fields_for_tile: continue
                    for field in FIELDS:
                        values=fields_for_tile[taxon][field]
                        codec=codecs[field]
                        raw, _, _ = encode_field(field, values, codec, result["heat_scales"][taxon]["scale"])
                        raw_parts.append(raw)
                        shape_records.append((taxon,field,values.shape,result["heat_scales"][taxon]["scale"]))
                tick=time.perf_counter()
                zipped=gzip.compress(b"".join(raw_parts),compresslevel=5 if layout=="history" else 6,mtime=0)
                enc_elapsed=time.perf_counter()-tick
                tick=time.perf_counter()
                group_decoded=decode_group(zipped,shape_records,variant)
                dec_elapsed=time.perf_counter()-tick
                for rec, expected, actual in zip(shape_records, raw_parts, group_decoded):
                    taxon,field,shape,heat_scale=rec
                    codec=codecs[field]
                    raw_rebuilt, _, _=encode_field(field, fields_for_tile[taxon][field],codec,heat_scale)
                    if raw_rebuilt != expected:
                        raise AssertionError("Grouped stream encoding was not stable")
                    direct=decoded_by_codec[(taxon,field,codec)]
                    if not np.array_equal(np.isnan(actual),np.isnan(direct)) or not np.allclose(actual,direct,equal_nan=True):
                        raise AssertionError("Group decoder disagrees with field decoder")
                layout_state.setdefault((layout,variant),[0,0,0.0,0.0])
                state=layout_state[(layout,variant)]; state[0]+=len(zipped)
                state[1]+=sum(map(len,raw_parts)); state[2]+=enc_elapsed; state[3]+=dec_elapsed
                timing_state[(layout,variant,"encode-group")]=timing_state.get((layout,variant,"encode-group"),0)+enc_elapsed
                timing_state[(layout,variant,"decode-group")]=timing_state.get((layout,variant,"decode-group"),0)+dec_elapsed
                fixture_key=(layout,variant)
                if fixtures and fixture_key not in fixture_written and y0==0 and x0==0 and t0==0:
                    fixture_path=fixtures/f"{region}-{layout}-{variant}.gz"
                    fixture_path.parent.mkdir(parents=True,exist_ok=True)
                    fixture_path.write_bytes(zipped)
                    fixture_written.add(fixture_key)
                    result.setdefault("browser_fixtures",[]).append({"file":fixture_path.name,"region":region,"layout":layout,
                        "variant":variant,"shape":shape_records[0][2],"fields":[
                            {"taxon":taxon,"field":field,"shape":shape,"codec":codecs[field],
                             "heat_scale":scale} for taxon,field,shape,scale in shape_records]})

        for layout,side,block in (("forecast",64,12),("history",32,24)):
            print(f"{region}: encoding {layout} layout", flush=True)
            for y0 in range(0,ny,side):
                for x0 in range(0,nx,side):
                    ys=slice(y0,min(y0+side,ny)); xs=slice(x0,min(x0+side,nx))
                    for t0 in range(0,min(len(dates),24) if layout=="history" else len(dates),block):
                        t1=min(t0+block,len(dates))
                        fields_for_tile={}
                        for taxon in TAXA:
                            fields_for_tile[taxon]={field:np.asarray(arrays[taxon][field][t0:t1,ys,xs])
                                                    for field in FIELDS}
                        record_block(layout,side,t0,t1,y0,x0,fields_for_tile)
                print(f"{region}: {layout} rows {min(y0+side,ny)}/{ny}",flush=True)
        for key,value in field_byte_state.items():
            layout,taxon,field,codec=key
            encoded,raw,timing=value
            result["variables"].append({"layout":layout,"taxon":taxon,"field":field,"codec":codec,
                "units":units[f"{taxon}/{field}"],"raw_bytes":int(raw),"standalone_gzip_bytes":int(encoded),
                "ratio":raw/encoded if encoded else None,"encode_decode_seconds":timing,
                "source":field_input_state[(layout,taxon,field)],
                "edge_cases":edge_state[(layout,taxon,field,codec)]})
        for (layout,variant),(size,raw_size,encode_sec,decode_sec) in layout_state.items():
            result["layouts"].setdefault(layout,{})[variant]={"compressed_bytes":int(size),
                "wire_bytes":int(raw_size),"compression_ratio":raw_size/size if size else None,
                "encode_seconds":encode_sec,"decode_seconds":decode_sec}
        result["layouts"] = {layout:{variant:stats for variant,stats in variants.items()}
                              for layout,variants in result["layouts"].items()}
        result["errors"]=[]
        for (layout,taxon,field,codec),stats in metric_state.items():
            report=stats.report()
            report.update(layout=layout,taxon=taxon,field=field,codec=codec,
                          interpolation_note="quantiles sample deterministic bilinear stencils within native tiles")
            result["errors"].append(report)
        result["timings_seconds"]={"field_streams":{f"{layout}/{codec}/{kind}":seconds
            for (layout,codec,kind),seconds in timing_state.items()}}
        result["tile_layout"]={"forecast":{"tile_size":64,"block_hours":12,"gzip_level":6},
                               "history":{"tile_size":32,"hours":24,"gzip_level":5}}
    for fields in arrays.values():
        for mapped in fields.values():
            del mapped
    shutil.rmtree(scratch,ignore_errors=True)
    return result


def projected_payload(report, pages_bytes, forecast_bytes, history_index, as_of):
    index=json.loads(history_index.read_text())
    trim=0; retained_pollen=0; retained_days={}
    for region, entry in index.items():
        for day,meta in entry.get("days",{}).items():
            age=(as_of-date.fromisoformat(day)).days
            size=sum(value.get("size",0) for value in meta.values())
            if age>7: trim+=size
            elif 1<=age<=7:
                retained_pollen+=meta.get("pollen",{}).get("size",0)
                retained_days.setdefault(region,[]).append(day)
    old_seven_day=pages_bytes-trim
    output={"as_of":as_of.isoformat(),"input_pages_bytes":pages_bytes,
            "history_bytes_removed":trim,"current_7day_payload_bytes":old_seven_day,
            "jan1_current_forecast_pollen_bytes":forecast_bytes,
            "current_history_pollen_bytes_kept":retained_pollen,"history_days_kept":retained_days,
            "scenario_note":"Each encoding scenario replaces Jan 1 forecast pollen bytes and the retained 7-day historical pollen tiles with 2026-12-28 sample bytes; all other current payload bytes are held constant.",
            "encoding_scenarios":{}}
    for region_result in report["runs"]:
        for layout,days in (("forecast",1),("history",7)):
            for variant,stats in region_result.get("layouts",{}).get(layout,{}).items():
                output["encoding_scenarios"].setdefault(variant,{"forecast_bytes":0,"history_7day_bytes":0})
                key="forecast_bytes" if layout=="forecast" else "history_7day_bytes"
                output["encoding_scenarios"][variant][key]+=stats["compressed_bytes"]*days
    for variant,values in output["encoding_scenarios"].items():
        values["projected_pages_bytes"]=(old_seven_day-forecast_bytes-retained_pollen+
            values["forecast_bytes"]+values["history_7day_bytes"])
    return output


def markdown(report):
    lines=["# SILAM pollen tile encoding benchmark", "",
           f"Generated: `{report['generated_utc']}`", "",
           "This is a display-tile benchmark only. Production remains `silam-f32-gzip-v2`.",
           "", "## Inputs", "", "| Region | Source/run | Grid | Hours | Note |", "|---|---|---:|---:|---|"]
    for r in report["runs"]:
        s=r["source"]; lines.append(f"| {r['region']} | {s['model_run']} | {s['dimensions']['rlat']}×{s['dimensions']['rlon']} | {s['dimensions']['time']} | `{s['url']}` |")
    lines += ["", "Only December 28, 2026 files were locally recoverable. The public THREDDS file catalog at benchmark time contained only December 29–31, 2026 and January 1, 2027 runs. No peak-season netCDF was available, so all quality and byte results below are winter-only and must not be used as peak-season production estimates.",
              "", "## Storage with native tile layouts", "",
              "Grouped files use the exact forecast layout (64×64, 12 hours, gzip level 6) and history layout (32×32, 24 hours, gzip level 5). Per-variable sizes below are separate field-only gzip streams for attribution; grouped totals include cross-field gzip compression.",
              "", "| Region | Layout | Encoding | Compressed bytes | Encode s | Decode s |", "|---|---|---|---:|---:|---:|"]
    for r in report["runs"]:
        for layout,variants in r.get("layouts",{}).items():
            for variant,stats in variants.items():
                lines.append(f"| {r['region']} | {layout} | {variant} | {stats['compressed_bytes']:,} | {stats['encode_seconds']:.2f} | {stats['decode_seconds']:.2f} |")
    lines += ["", "## Per-variable standalone gzip sizes", "",
              "| Region | Layout | Taxon | Variable | Codec | Bytes | Float32 bytes / encoded bytes |", "|---|---|---|---|---|---:|---:|"]
    for r in report["runs"]:
        for row in r["variables"]:
            lines.append(f"| {r['region']} | {row['layout']} | {row['taxon']} | {row['field']} ({row['units']}) | {row['codec']} | {row['standalone_gzip_bytes']:,} | {row['ratio']:.2f}× |")
    lines += ["", "## Quantization error and interpolation", "",
        "Absolute error quantiles use a deterministic sample of up to 64 source values per native tile/time block; maxima and category-crossing counts are exact for the scanned input. Relative error is reported only where the reference is above the stated meaningful-positive floor. Bilinear metrics sample deterministic stencils wholly within native tiles.",
              "", "| Region | Layout | Taxon | Variable | Codec | Max abs | Abs p95 sample | Rel floor | Max rel | Rel p95 sample | Threshold crossings | Bilinear max abs |", "|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in report["runs"]:
        for e in r.get("errors",[]):
            interp=e.get("interpolation",{})
            lines.append(f"| {r['region']} | {e['layout']} | {e['taxon']} | {e['field']} | {e['codec']} | {e['max_abs']:.6g} | {e['abs_p95_sample']:.6g} | {e['relative_floor']} | {e['max_relative']:.6g} | {e['relative_p95_sample']:.6g} | {e['threshold_crossings']:,} | {interp.get('max_abs',0):.6g} |")
    if report.get("payload_projection"):
        p=report["payload_projection"]
        lines += ["", "## Pages payload projection", "",
                  f"The Jan 1, 2027 successful build was **{p['input_pages_bytes']:,} bytes**. Applying seven-day retention to its live history index removes **{p['history_bytes_removed']:,} bytes**, projecting **{p['current_7day_payload_bytes']:,} bytes** with production encoding. The experimental rows replace the Jan 1 forecast pollen and retained 7-day historical pollen bytes with the December 28 sample; non-pollen forecast, station, weather, onset and static files are held constant.",
                  "", "| Experimental grouped encoding | Projected Pages bytes |", "|---|---:|"]
        for key,value in p["encoding_scenarios"].items(): lines.append(f"| {key} | {value['projected_pages_bytes']:,} |")
    lines += ["", "## Recommendation", "",
              "Keep the current production format until representative active-season data are available. The logarithmic concentration code preserves zero and missing separately and uses a 0.0001 grains/m³ linear low range below 0.1, then 2% logarithmic steps. Heat sum uses a run/taxon-specific fixed-point scale with 0.01 deg_time precision whenever the observed maximum permits it; pollen left maps 0–1 to 0–254 (missing 255). The UInt16 pollen-left comparison is included to show whether the extra precision is worth its bytes. Review winter results as a compression/edge-case check only; they do not establish peak-season savings or threshold safety.",
              "", "## Reproduction", "",
              "```sh", "python scripts/benchmark_silam_encoding.py \\",
              "  --run regional=/path/to/SILAM-POLLEN-regional_v6_1_YYYYMMDD00.nc4 \\",
              "  --run europe=/path/to/SILAM-POLLEN-europe_v6_1_YYYYMMDD00.nc4 \\",
              "  --report /tmp/silam-encoding.json \\",
              "  --markdown docs/silam-encoding-benchmark.md \\",
              "  --fixtures /tmp/silam-fixtures", "node scripts/benchmark_silam_decode.mjs /tmp/silam-fixtures", "```",
              "", "The January 1 source netCDF files are normally kept briefly by THREDDS. The benchmark report records source run dates and file URLs so repeat runs can be compared when another active-season input is available.", ""]
    return "\n".join(lines)


def parse_run(value):
    region, separator, path=value.partition("=")
    if not separator or region not in REGIONS:
        raise argparse.ArgumentTypeError("Use region=/path/to/file for regional or europe")
    return region,Path(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",action="append",type=parse_run,required=True)
    parser.add_argument("--report",type=Path,required=True)
    parser.add_argument("--markdown",type=Path)
    parser.add_argument("--fixtures",type=Path)
    parser.add_argument("--current-pages-bytes",type=int)
    parser.add_argument("--current-forecast-pollen-bytes",type=int)
    parser.add_argument("--history-index",type=Path)
    parser.add_argument("--history-as-of",type=date.fromisoformat)
    args=parser.parse_args()
    inputs=dict(args.run)
    if set(inputs)!=set(REGIONS): raise SystemExit("Provide one regional and one europe run")
    args.report.parent.mkdir(parents=True,exist_ok=True)
    if args.fixtures:
        args.fixtures.mkdir(parents=True,exist_ok=True)
    report={"schema":1,"generated_utc":datetime_now(),"codecs":{
        "log16":{"linear_floor":LINEAR_FLOOR,"linear_step":LINEAR_STEP,"relative_step":0.02,"missing":LOG_MISSING,"zero":0},
        "heat16":{"preferred_precision":0.01,"missing":HEAT_MISSING},
        "left8":{"scale":254,"missing":LEFT8_MISSING},"left16":{"scale":MAX_CODE,"missing":LEFT16_MISSING},
        "thresholds":THRESHOLDS},"runs":[]}
    for region,path in ((region,inputs[region]) for region in REGIONS):
        if not path.is_file(): raise SystemExit(f"Missing input: {path}")
        result=run_input(region,path,args.report, args.fixtures)
        report["runs"].append(result)
    if args.fixtures:
        fixtures=[fixture for result in report["runs"] for fixture in result.get("browser_fixtures",[])]
        (args.fixtures/"manifest.json").write_text(json.dumps({
            "codecs":report["codecs"],"fixtures":fixtures},indent=2)+"\n")
    if all((args.current_pages_bytes,args.current_forecast_pollen_bytes,args.history_index,args.history_as_of)):
        report["payload_projection"]=projected_payload(report,args.current_pages_bytes,
            args.current_forecast_pollen_bytes,args.history_index,args.history_as_of)
    args.report.write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    if args.markdown: args.markdown.write_text(markdown(report))
    print(json.dumps({"report":str(args.report),"runs":[{"region":r["region"],"source":r["source"],
        "layouts":r["layouts"]} for r in report["runs"]],"payload_projection":report.get("payload_projection")},indent=2))


def datetime_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


if __name__ == "__main__":
    main()
