"""Extract a daily weather archive from a SILAM 00 UTC run.

The day is the run's UTC date; use forecast-hour endpoints +1,...,+24.
Preserve provenance and source metadata. Never label this as observations.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import netCDF4 as nc
import numpy as np

def daily_weather(ds, region, url, dest, td, yd, xd, dates, projection, day_offset=0):
    match = re.search(r"_(\d{10})\.nc4$", url)
    if not match:
        raise ValueError(f"Unrecognized model run URL: {url}")
    run = datetime.strptime(match[1], "%Y%m%d%H").replace(tzinfo=timezone.utc)
    if run.hour != 0:
        raise ValueError(f"Expected 00 UTC run: {run}")
    if day_offset < 0: raise ValueError('Negative forecast day')
    start = 24 * day_offset
    day = run + timedelta(days=day_offset)
    expected = [(day+timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%S") for i in range(1,25)]
    actual = [d.strftime("%Y-%m-%dT%H:%M:%S") for d in dates]
    if actual[start:start+24] != expected:
        raise ValueError("Missing or irregular 24 forecast-hour endpoints")
    source_attrs = {}
    def get(name, units):
        v = ds[name]
        if v.dimensions != (td,yd,xd) or v.units not in units:
            raise ValueError(f"Unexpected {name} dimensions/units: {v.dimensions}, {v.units}")
        source_attrs[name] = {k:str(v.getncattr(k)) for k in v.ncattrs()}
        a = np.ma.asarray(v[start:start+24,:,:],dtype=np.float32).filled(np.nan)
        if not np.isfinite(a).any():
            raise ValueError(f"No valid data for {name}")
        return a
    t = get("temp_2m", {"K"}) - np.float32(273.15)
    rh = get("relat_humid_2m", {"frac.","1","fraction"})
    if np.nanmin(rh)<-0.05 or np.nanmax(rh)>1.05:
        raise ValueError("Unexpected relative humidity range")
    vpd = 0.6108*np.exp(17.27*t/(t+237.3))*(1-np.clip(rh,0,1))
    fields = {
        "temp_mean": (np.mean(t,axis=0), "degree_Celsius", "mean of hourly 2 m temperatures"),
        "vpd_max": (np.max(vpd,axis=0), "kPa", "maximum hourly VPD derived from 2 m temperature and RH"),
    }
    del t,rh,vpd
    p = get("prec_rate", {"kg/m2s","kg m-2 s-1"})
    fields["precip_sum"] = (np.sum(p,axis=0)*3600, "mm", "sum of hourly precipitation rates multiplied by 3600 s")
    del p
    w = get("windspeed_10m", {"m/s","m s-1"})
    fields["wind_mean"] = (np.mean(w,axis=0), "m s-1", "mean of hourly 10 m wind speeds")
    del w
    import json
    dest.mkdir(parents=True,exist_ok=True)
    date=day.strftime("%Y-%m-%d")
    path=dest/f"{region}-{date}.nc"
    tmp=path.with_suffix(".tmp")
    with nc.Dataset(tmp,"w",format="NETCDF4") as out:
        out.setncatts({
            "Conventions":"CF-1.8",
            "title":"SILAM daily short-range forecast weather summaries",
            "region":region,"source_url":url,"model_run_utc":run.isoformat(),
            "date_utc":date,"forecast_hour_start":start+1,"forecast_hour_end":start+24,
            "sampling_convention":"24 hourly forecast endpoints 01 UTC through next-day 00 UTC",
            "precipitation_assumption":"hourly rate is representative of the preceding hour; verify against source metadata",
            "source_variable_attributes":json.dumps(source_attrs),
            "generated_utc":datetime.now(timezone.utc).isoformat(),
        })
        for dim,std in ((yd,"grid_latitude"),(xd,"grid_longitude")):
            out.createDimension(dim,len(ds.dimensions[dim]))
            v=out.createVariable(dim,"f8",(dim,))
            v[:]=ds[dim][:]
            v.setncatts({"units":"degrees","standard_name":std})
        out.createDimension("time",1)
        out.createDimension("nv",2)
        tv=out.createVariable("time","f8",("time",))
        tv.units="hours since 1970-01-01 00:00:00 UTC"
        tv.calendar="standard"
        tv.standard_name="time"
        tv.bounds="time_bounds"
        hour=day.timestamp()/3600
        tv[:]=hour+12
        out.createVariable("time_bounds","f8",("time","nv"))[:]=[[hour,hour+24]]
        pole=out.createVariable("rotated_pole","i1")
        pole.setncatts({"grid_mapping_name":"rotated_latitude_longitude",
                        "grid_north_pole_latitude":projection["pole"],
                        "grid_north_pole_longitude":(projection["centralLon"]%360)-180,
                        "north_pole_grid_longitude":0.0})
        for name,(a,units,desc) in fields.items():
            v=out.createVariable(name,"f4",("time",yd,xd),zlib=True,complevel=6,
                                 shuffle=True,fill_value=np.float32(np.nan))
            v[0,:,:]=a
            v.setncatts({"units":units,"long_name":desc,"grid_mapping":"rotated_pole",
                        "cell_methods":"time: "+("maximum" if name=="vpd_max" else "sum" if name=="precip_sum" else "mean")})
            if not np.isfinite(a).any():
                raise ValueError(f"No valid daily values for {name}")
            print(f"Weather {region} {date} {name}: valid={np.isfinite(a).mean():.6f}, range={np.nanmin(a):.4g}..{np.nanmax(a):.4g}",flush=True)
    # Check persisted coordinates, values and provenance before publishing.
    with nc.Dataset(tmp) as out:
        assert out.date_utc==date and out.source_url==url
        for name,(a,_,_) in fields.items():
            restored=np.ma.asarray(out[name][0],dtype=np.float32).filled(np.nan)
            if not np.array_equal(a,restored,equal_nan=True):
                raise ValueError(f"Archive roundtrip mismatch: {name}")
    tmp.replace(path)
    print(f"Daily weather archive: {path.name} {path.stat().st_size} bytes",flush=True)
    return path
