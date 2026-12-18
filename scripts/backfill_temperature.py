"""Backfill Northern Europe daily temperature for winter chilling.

Retrieve just 24 hourly temperature slices from OPeNDAP, not the full
pollen files. Prefer the native regional grid and fall back to European
v6.1.1. Interpolate daily means in rotated-grid coordinates; no extrapolation.
"""
import argparse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import time
import json
import netCDF4 as nc
import numpy as np
from scipy.interpolate import RegularGridInterpolator

HOST = "https://thredds.silam.fmi.fi/thredds"
MODELS = {"regional": "silam_regional_pollen_v6_1",
          "europe": "silam_europe_pollen_v6_1_1"}

def aggregate_url(region):
    model = MODELS[region]
    return f"{HOST}/dodsC/{model}/{model}_best.ncd"

def file_url(region, day):
    model = MODELS[region]
    version = "6_1" if region == "regional" else "6_1_1"
    return f"{HOST}/dodsC/{model}/files/SILAM-POLLEN-{region}_v{version}_{day:%Y%m%d}00.nc4"

def stamp(d):
    return d.strftime("%Y-%m-%dT%H:%M:%S")

def expected_times(day):
    run = datetime.combine(day, datetime.min.time())
    return [stamp(run+timedelta(hours=i)) for i in range(1,25)]

def decode(v):
    return [stamp(t) for t in nc.num2date(v[:],v.units,getattr(v,"calendar","standard"))]

def grid(ds):
    v=ds["temp_2m"]
    assert v.dimensions == ("time","rlat","rlon") and v.units=="K"
    x=np.asarray(ds["rlon"][:],dtype=float)
    y=np.asarray(ds["rlat"][:],dtype=float)
    p=ds[v.grid_mapping]
    assert p.grid_mapping_name=="rotated_latitude_longitude"
    assert np.isclose(getattr(p,"north_pole_grid_longitude",0),0)
    pole=float(p.grid_north_pole_latitude)
    center=(float(p.grid_north_pole_longitude)+360)%360-180
    assert np.all(np.diff(x)>0) and np.all(np.diff(y)>0)
    return x,y,pole,center

def transform(target, source):
    x,y,p,c=target
    sx,sy,sp,sc=source
    a,b=np.meshgrid(np.deg2rad(x),np.deg2rad(y))
    p=np.deg2rad(p)
    lat=np.arcsin(np.clip(np.sin(p)*np.sin(b)+np.cos(p)*np.cos(b)*np.cos(a),-1,1))
    lon=np.deg2rad(c)+np.arctan2(np.cos(b)*np.sin(a),np.sin(p)*np.cos(b)*np.cos(a)-np.cos(p)*np.sin(b))
    q=np.deg2rad(sp); lon=lon-np.deg2rad(sc)
    xx=np.rad2deg(np.arctan2(np.cos(lat)*np.sin(lon),np.cos(q)*np.sin(lat)+np.sin(q)*np.cos(lat)*np.cos(lon)))
    yy=np.rad2deg(np.arcsin(np.clip(np.sin(q)*np.sin(lat)-np.cos(q)*np.cos(lat)*np.cos(lon),-1,1)))
    assert xx.min()>=sx[0] and xx.max()<=sx[-1] and yy.min()>=sy[0] and yy.max()<=sy[-1]
    ix0=max(0,int(np.searchsorted(sx,xx.min()))-1)
    ix1=min(len(sx),int(np.searchsorted(sx,xx.max()))+1)
    iy0=max(0,int(np.searchsorted(sy,yy.min()))-1)
    iy1=min(len(sy),int(np.searchsorted(sy,yy.max()))+1)
    return slice(iy0,iy1),slice(ix0,ix1),np.stack([yy,xx],axis=-1)

def read_day(ds, day, ys, xs, aggregate):
    times=decode(ds["time"])
    wanted=expected_times(day)
    if wanted[0] not in times:
        raise KeyError("Date outside available time axis")
    i=times.index(wanted[0])
    if times[i:i+24]!=wanted:
        raise ValueError("Incomplete first 24 forecast hours")
    run=day.isoformat()+"T00:00:00"
    # Best time series is accepted only when all 24 records identify this run.
    if aggregate:
        if "time_run" not in ds.variables:
            raise ValueError("Best series has no time_run coordinate")
        tr=ds["time_run"]
        if tr.dimensions!=("time",):
            raise ValueError("Unexpected time_run dimensions")
        runs=decode(tr)[i:i+24]
        if any(t!=run for t in runs):
            raise ValueError(f"Best series does not contain only {run}: {sorted(set(runs))}")
    v=ds["temp_2m"]
    if v.dimensions!=("time","rlat","rlon") or v.units!="K":
        raise ValueError("Unexpected temperature metadata")
    a=np.ma.asarray(v[i:i+24,ys,xs],dtype=np.float32).filled(np.nan)
    if a.shape[0]!=24 or not np.isfinite(a).all():
        raise ValueError("Incomplete or missing hourly temperatures")
    if a.min()<180 or a.max()>340:
        raise ValueError("Implausible Kelvin temperatures")
    return (np.mean(a,axis=0,dtype=np.float64)-273.15), {k:str(v.getncattr(k)) for k in v.ncattrs()}

def same_grid(a,b):
    return a[2:]==b[2:] and len(a[0])==len(b[0]) and len(a[1])==len(b[1]) and np.allclose(a[0],b[0],atol=1e-5,rtol=0) and np.allclose(a[1],b[1],atol=1e-5,rtol=0)

def save(dest,day,target,a,source,sourcegrid,url,attrs):
    x,y,p,c=target
    sx,sy,sp,sc=sourcegrid
    path=dest/f"regional-temperature-{day.isoformat()}.nc"
    tmp=path.with_suffix(".tmp")
    a=np.asarray(a,dtype=np.float32)
    assert a.shape==(len(y),len(x)) and np.isfinite(a).all()
    with nc.Dataset(tmp,"w",format="NETCDF4") as ds:
        ds.setncatts({"Conventions":"CF-1.8","title":"SILAM daily short-range forecast temperature backfill",
                     "region":"regional","source_model":MODELS[source],"source_url":url,
                     "model_run_utc":day.isoformat()+"T00:00:00+00:00","date_utc":day.isoformat(),
                     "forecast_hour_start":1,"forecast_hour_end":24,
                     "sampling_convention":"24 hourly forecast endpoints 01 UTC through next-day 00 UTC",
                     "source_grid_nx":len(sx),"source_grid_ny":len(sy),
                     "source_grid_dx_degrees":float(np.median(np.diff(sx))),
                     "source_grid_dy_degrees":float(np.median(np.diff(sy))),
                     "source_grid_pole_latitude":sp,"source_grid_central_longitude":sc,
                     "interpolation":"none (native grid)" if source=="regional" else "bilinear on daily means in source rotated coordinates; no extrapolation",
                     "source_variable_attributes":json.dumps(attrs),
                     "generated_utc":datetime.now(timezone.utc).isoformat()})
        for name,values,std in (("rlat",y,"grid_latitude"),("rlon",x,"grid_longitude")):
            ds.createDimension(name,len(values))
            v=ds.createVariable(name,"f8",(name,))
            v[:]=values;v.units="degrees";v.standard_name=std
        ds.createDimension("time",1);ds.createDimension("nv",2)
        t=ds.createVariable("time","f8",("time",))
        t.units="hours since 1970-01-01 00:00:00 UTC";t.calendar="standard";t.standard_name="time";t.bounds="time_bounds"
        hour=datetime.combine(day,datetime.min.time(),timezone.utc).timestamp()/3600
        t[:]=hour+12
        ds.createVariable("time_bounds","f8",("time","nv"))[:]=[[hour,hour+24]]
        pole=ds.createVariable("rotated_pole","i1")
        pole.setncatts({"grid_mapping_name":"rotated_latitude_longitude","grid_north_pole_latitude":p,
                       "grid_north_pole_longitude":(c%360)-180,"north_pole_grid_longitude":0.0})
        v=ds.createVariable("temp_mean","f4",("time","rlat","rlon"),zlib=True,complevel=6,shuffle=True,fill_value=np.float32(np.nan))
        v[0]=a;v.units="degree_Celsius";v.long_name="mean hourly 2 m temperatures";v.grid_mapping="rotated_pole";v.cell_methods="time: mean"
    with nc.Dataset(tmp) as ds:
        assert np.array_equal(ds["temp_mean"][0],a)
    tmp.replace(path)
    print(f"Saved {path.name} source={source} bytes={path.stat().st_size} range={a.min():.2f}..{a.max():.2f}",flush=True)

def main(start,end,dest):
    dest.mkdir(parents=True,exist_ok=True)
    datasets={k:nc.Dataset(aggregate_url(k)) for k in MODELS}
    failed=[]
    try:
        grids={k:grid(ds) for k,ds in datasets.items()}
        target=grids["regional"]
        assert (len(target[0]),len(target[1]))==(750,800)
        assert np.allclose(target[2:],[26.7,15])
        assert (len(grids["europe"][0]),len(grids["europe"][1]))==(549,459)
        assert np.allclose(grids["europe"][2:],[30,0])
        ys,xs,points=transform(target,grids["europe"])
        print("European subset:",ys,xs,flush=True)
        available={k:set(decode(ds["time"])) for k,ds in datasets.items()}
        for n in range((end-start).days+1):
            day=start+timedelta(days=n)
            path=dest/f"regional-temperature-{day.isoformat()}.nc"
            if path.exists(): continue
            errors=[]
            for region in ("regional","europe"):
                if expected_times(day)[0] not in available[region]: continue
                gy,gx=(slice(None),slice(None)) if region=="regional" else (ys,xs)
                for attempt in range(2):
                    try:
                        url=aggregate_url(region)
                        try:
                            a,attrs=read_day(datasets[region],day,gy,gx,True)
                        except Exception as e:
                            print(f"{day} {region} best series: {e}; trying individual run",flush=True)
                            url=file_url(region,day)
                            with nc.Dataset(url) as ds:
                                if not same_grid(grid(ds),grids[region]):
                                    raise ValueError("Individual file grid mismatch")
                                a,attrs=read_day(ds,day,gy,gx,False)
                        if region=="europe":
                            sx,sy,*_=grids[region]
                            a=RegularGridInterpolator((sy[ys],sx[xs]),a,bounds_error=True)(points)
                        save(dest,day,target,a,region,grids[region],url,attrs)
                        break
                    except Exception as e:
                        errors.append(f"{region}: {e!r}")
                        print(f"{day} attempt {attempt+1}: {errors[-1]}",flush=True)
                        if attempt==0: time.sleep(2)
                if path.exists(): break
            if not path.exists():
                failed.append({"date":day.isoformat(),"errors":errors})
        (dest/"backfill-report.json").write_text(json.dumps({"start":str(start),"end":str(end),"failed":failed,"files":len(list(dest.glob("*.nc")))},indent=2))
        if failed:
            raise SystemExit(f"Failed dates: {len(failed)}")
    finally:
        for ds in datasets.values(): ds.close()

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start",type=date.fromisoformat,required=True)
    p.add_argument("--end",type=date.fromisoformat,required=True)
    p.add_argument("--dest",type=Path,required=True)
    a=p.parse_args()
    if a.end<a.start: p.error("end precedes start")
    main(a.start,a.end,a.dest)
