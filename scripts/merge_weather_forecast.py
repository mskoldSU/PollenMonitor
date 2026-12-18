"""Merge complete daily weather fields on the Northern Europe grid.

Prefer native regional days; append only later European days. Keep source
run, lead hours and interpolation method per day in the output.
"""
import argparse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import netCDF4 as nc
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from backfill_temperature import transform, same_grid

NAMES=("temp_mean","precip_sum","wind_mean","vpd_max")
UNITS=("degree_Celsius","mm","m s-1","kPa")
def geometry(ds):
    x=np.asarray(ds["rlon"][:],dtype=float)
    y=np.asarray(ds["rlat"][:],dtype=float)
    p=ds["rotated_pole"]
    return x,y,float(p.grid_north_pole_latitude),(float(p.grid_north_pole_longitude)+360)%360-180

def entries(folder,region):
    out={}
    for path in sorted(folder.glob(f"{region}-*.nc")):
        with nc.Dataset(path) as ds:
            day=date.fromisoformat(ds.date_utc)
            run=datetime.fromisoformat(ds.model_run_utc)
            h0,h1=int(ds.forecast_hour_start),int(ds.forecast_hour_end)
            assert h1-h0==23 and run.hour==0 and run.date()+timedelta(days=(h0-1)//24)==day
            assert h0%24==1 and ds.region==region
            assert day not in out
            out[day]=dict(path=path,run=run.isoformat(),h0=h0,h1=h1,url=ds.source_url,region=region)
    if not out:
        raise ValueError(f"No {region} forecast weather files")
    if len({v["run"] for v in out.values()})!=1:
        raise ValueError(f"Mixed runs within {region}")
    return out

def merge(root,dest):
    reg=entries(root/"regional","regional")
    eur=entries(root/"europe","europe")
    first,last=min(reg),max(reg)
    combined=dict(reg)
    combined.update({d:v for d,v in eur.items() if d>last})
    days=sorted(combined)
    if days != [first+timedelta(days=i) for i in range((days[-1]-first).days+1)]:
        raise ValueError("Non-contiguous combined forecast dates")
    if days[-1]==last:
        print("WARNING: European run does not extend regional forecast",flush=True)
    with nc.Dataset(reg[first]["path"]) as ds:
        target=geometry(ds)
    with nc.Dataset(eur[min(eur)]["path"]) as ds:
        source=geometry(ds)
    assert (len(target[0]),len(target[1]))==(750,800)
    assert (len(source[0]),len(source[1]))==(549,459)
    assert np.allclose(target[2:],[26.7,15])
    assert np.allclose(source[2:],[30,0])
    ys,xs,points=transform(target,source)
    sx,sy,*_=source
    def read(entry,name):
        with nc.Dataset(entry["path"]) as ds:
            region=entry["region"]
            assert same_grid(geometry(ds),target if region=="regional" else source)
            v=ds[name]
            assert v.units==UNITS[NAMES.index(name)] and v.dimensions==("time","rlat","rlon")
            a=np.ma.asarray(v[0],dtype=np.float32).filled(np.nan)
            if region=="europe":
                a=RegularGridInterpolator((sy[ys],sx[xs]),a[ys,xs],bounds_error=True)(points).astype(np.float32)
            if not np.isfinite(a).all():
                raise ValueError(f"Missing values in {entry['path']} {name}")
            return a
    # Compare overlapping days to quantify the change in meteorological model.
    for day in sorted(reg.keys() & eur.keys()):
        for name in NAMES:
            diff=read(eur[day],name)-read(reg[day],name)
            print(f"Overlap {day} {name}: Europe minus regional mean={diff.mean():.3f}, RMS={np.sqrt(np.mean(diff**2)):.3f}",flush=True)
    x,y,p,c=target
    dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=dest.with_suffix(".tmp")
    with nc.Dataset(tmp,"w",format="NETCDF4") as ds:
        ds.setncatts({"Conventions":"CF-1.8","title":"SILAM combined Northern Europe daily weather forecast",
                     "region":"regional","generated_utc":datetime.now(timezone.utc).isoformat(),
                     "selection":"native regional complete days first; European v6.1 only after last regional day",
                     "sampling_convention":"24 hourly forecast endpoints 01 UTC through following 00 UTC",
                     "interpolation":"bilinear interpolation of daily summaries in European rotated grid; no extrapolation",
                     "forecast_not_observations":"true"})
        for name,values,std in (("rlat",y,"grid_latitude"),("rlon",x,"grid_longitude")):
            ds.createDimension(name,len(values))
            v=ds.createVariable(name,"f8",(name,));v[:]=values;v.units="degrees";v.standard_name=std
        ds.createDimension("time",len(days));ds.createDimension("nv",2)
        t=ds.createVariable("time","f8",("time",))
        t.units="hours since 1970-01-01 00:00:00 UTC";t.calendar="standard";t.standard_name="time";t.bounds="time_bounds"
        hours=np.array([datetime.combine(d,datetime.min.time(),timezone.utc).timestamp()/3600 for d in days])
        t[:]=hours+12
        ds.createVariable("time_bounds","f8",("time","nv"))[:]=np.stack([hours,hours+24],axis=1)
        pole=ds.createVariable("rotated_pole","i1")
        pole.setncatts({"grid_mapping_name":"rotated_latitude_longitude","grid_north_pole_latitude":p,
                       "grid_north_pole_longitude":(c%360)-180,"north_pole_grid_longitude":0.0})
        for name in ("source_model","source_url","model_run_utc","interpolation_method"):
            ds.createVariable(name,str,("time",))
        for name in ("forecast_hour_start","forecast_hour_end"):
            ds.createVariable(name,"i4",("time",))
        for name,units in zip(NAMES,UNITS):
            v=ds.createVariable(name,"f4",("time","rlat","rlon"),zlib=True,complevel=6,shuffle=True,fill_value=np.float32(np.nan))
            v.units=units;v.grid_mapping="rotated_pole"
            v.cell_methods="time: "+("maximum" if name=="vpd_max" else "sum" if name=="precip_sum" else "mean")
        for i,day in enumerate(days):
            e=combined[day];native=e["region"]=="regional"
            ds["source_model"][i]="silam_"+e["region"]+"_pollen_v6_1"
            ds["source_url"][i]=e["url"];ds["model_run_utc"][i]=e["run"]
            ds["interpolation_method"][i]="none" if native else "bilinear"
            ds["forecast_hour_start"][i]=e["h0"];ds["forecast_hour_end"][i]=e["h1"]
            for name in NAMES:
                ds[name][i]=read(e,name)
            print(f"Combined {day}: {e['region']} run={e['run']} hours={e['h0']}..{e['h1']}",flush=True)
    with nc.Dataset(tmp) as ds:
        assert len(ds.dimensions["time"])==len(days)
        for i,d in enumerate(days):
            for name in NAMES:
                assert np.array_equal(ds[name][i],read(combined[d],name))
    tmp.replace(dest)
    print(f"Combined weather forecast: {dest}, {len(days)} days, {dest.stat().st_size} bytes",flush=True)
    summary={"first":str(days[0]),"last":str(days[-1]),"native_days":len(reg),"interpolated_days":len(days)-len(reg),
             "bytes":dest.stat().st_size,"days":[{"date":str(d),**{k:v for k,v in combined[d].items() if k!="path"}} for d in days]}
    dest.with_suffix(".json").write_text(json.dumps(summary,indent=2)+"\n")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--dest",type=Path,required=True)
    a=p.parse_args()
    merge(a.root,a.dest)
