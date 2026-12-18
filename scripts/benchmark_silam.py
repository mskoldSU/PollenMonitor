"""One-off benchmark: full SILAM file -> local daily summaries and static point-query tiles.
No forecasts or archives are published. Report sizes and timings, then delete test data.
"""
import argparse
import gzip
import json
import resource
import shutil
import subprocess
import time
from pathlib import Path
from datetime import datetime, timezone
import xml.etree.ElementTree as ET
from urllib.request import urlopen
import re
import netCDF4 as nc
import numpy as np

HOST = "https://thredds.silam.fmi.fi/thredds"
TAXA = ("ALDER_m22", "BIRCH_m22", "HAZEL_m23")
WEATHER = ("temp_2m", "relat_humid_2m", "prec_rate", "windspeed_10m")
TILE = 64

def latest(region):
    model = f"silam_{region}_pollen_v6_1"
    with urlopen(f"{HOST}/catalog/{model}/files/catalog.xml", timeout=60) as r:
        root = ET.fromstring(r.read())
    pattern = re.compile(rf"SILAM-POLLEN-{region}_v6_1_\d{{10}}\.nc4$")
    paths = sorted({e.get("urlPath") for e in root.iter()
                    if e.get("urlPath") and pattern.search(e.get("urlPath"))})
    if not paths:
        raise ValueError(f"No physical model files found in {model} catalogue")
    return f"{HOST}/fileServer/{paths[-1]}"

def run(region, work, report):
    work.mkdir(parents=True, exist_ok=True)
    file = work / "run.nc4"
    report.parent.mkdir(parents=True, exist_ok=True)
    out = {"region":region, "started":datetime.now(timezone.utc).isoformat(),
           "tile_size":TILE, "phases":{}, "variables":{}}
    def save():
        out["peak_rss_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
        report.write_text(json.dumps(out, indent=2)+"\n")
    def phase(name, start, **extra):
        out["phases"][name] = dict(seconds=round(time.monotonic()-start,2),
            free_disk_bytes=shutil.disk_usage(work).free, **extra)
        save()
        print(name, out["phases"][name], flush=True)
    start=time.monotonic()
    out["initial_free_disk_bytes"]=shutil.disk_usage(work).free
    try:
        url=latest(region)
        out["url"]=url
        save()
        print("Downloading",url,flush=True)
        subprocess.run(["curl","--fail","--location","--silent","--show-error",
                        "--retry","2","--retry-delay","5","--connect-timeout","30",
                        "--max-time","1200","--output",str(file),url],check=True)
        phase("download",start,bytes=file.stat().st_size)
        start=time.monotonic()
        fields={}
        with nc.Dataset(file) as ds:
            v0=ds["poll_left_POLLEN_"+TAXA[0]]
            td,yd,xd=v0.dimensions
            tv=ds[td]
            dates=nc.num2date(tv[:],tv.units,getattr(tv,"calendar","standard"))
            timestamps=[d.isoformat()+"Z" for d in dates]
            daykeys=np.array([d.strftime("%Y-%m-%d") for d in dates])
            days=sorted(set(daykeys))
            groups=[np.flatnonzero(daykeys==d) for d in days]
            # Only complete UTC days used for daily meteorological summaries.
            complete=[i for i,g in enumerate(groups) if len(g)==24 and
                      {dates[j].hour for j in g}==set(range(24))]
            nx,ny=len(ds.dimensions[xd]),len(ds.dimensions[yd])
            nt=len(dates)
            out.update(nx=nx,ny=ny,hourly_steps=nt,first=timestamps[0],last=timestamps[-1],
                       daily_steps=len(days),complete_weather_days=len(complete),
                       daily_dates=days,weather_dates=[days[i] for i in complete])
            def get(name):
                v=ds[name]
                dims=v.dimensions
                ix=[]
                kept=[]
                vertical={}
                for d in dims:
                    if d in (td,yd,xd):
                        ix.append(slice(None));kept.append(d)
                    else:
                        if d not in ds.variables or ds[d].ndim!=1:
                            if len(ds.dimensions[d])!=1: raise ValueError((name,dims))
                            level=0
                        else:
                            level=int(np.argmin(ds[d][:]))
                            vertical[d]=float(ds[d][level])
                        ix.append(level)
                if set(kept)!={td,yd,xd}: raise ValueError((name,dims))
                a=np.ma.asarray(v[tuple(ix)],dtype=np.float32).filled(np.nan)
                a=np.transpose(a,[kept.index(d) for d in (td,yd,xd)])
                out["variables"][name]={"dimensions":dims,"units":getattr(v,"units",""),
                                        "vertical_selection":vertical,"shape":a.shape,
                                        "valid_fraction":float(np.isfinite(a).mean())}
                print(name,a.shape,vertical,flush=True)
                return a
            for taxon in TAXA:
                name="cnc_POLLEN_"+taxon
                fields[name]=get(name)
                for prefix in ("heatsum_", "poll_left_"):
                    name=prefix+"POLLEN_"+taxon
                    a=get(name)
                    fields[name]=a[[g[-1] for g in groups]]
                    del a
            phase("pollen_extraction",start)
            start=time.monotonic()
            t=get("temp_2m")
            rh=get("relat_humid_2m")
            if out["variables"]["temp_2m"]["units"].lower() in ("k","kelvin"):
                t-=273.15
            else:
                raise ValueError("Check temperature units")
            units=out["variables"]["relat_humid_2m"]["units"]
            if units in ("%","percent"):
                rh/=100
            elif units not in ("1","fraction","", "0..1","0-1"):
                print("Check relative humidity units:",units,flush=True)
            out["rh_range"]=[float(np.nanmin(rh)),float(np.nanmax(rh))]
            if out["rh_range"][0]<-0.05 or out["rh_range"][1]>1.05:
                raise ValueError("RH not a fraction")
            vpd=0.6108*np.exp(17.27*t/(t+237.3))*(1-np.clip(rh,0,1))
            def aggregate(a, func):
                if not complete:
                    return np.empty((0,ny,nx),dtype=np.float32)
                return np.stack([func(a[groups[i]],axis=0) for i in complete]).astype(np.float32)
            fields["daily_temp_c"]=aggregate(t,np.mean)
            fields["daily_vpd_max_kpa"]=aggregate(vpd,np.max)
            del t,rh,vpd
            p=get("prec_rate")
            fields["daily_precip_mm"]=aggregate(p,np.sum)*3600
            del p
            w=get("windspeed_10m")
            fields["daily_wind_ms"]=aggregate(w,np.mean)
            del w
            phase("weather_extraction",start)
        start=time.monotonic()
        # One gzip stream per tile; fixed variable blocks, row-major [time,y,x].
        # Float32 is lossless relative to these extracted float32 arrays.
        # Weather and pollen could later be served as separate products.
        tiles=work/"tiles"
        tiles.mkdir(exist_ok=True)
        sizes=[]
        for y in range(0,ny,TILE):
            for x in range(0,nx,TILE):
                path=tiles/f"{y//TILE}_{x//TILE}.bin.gz"
                with gzip.open(path,"wb",compresslevel=6) as stream:
                    for a in fields.values():
                        stream.write(np.ascontiguousarray(a[:,y:y+TILE,x:x+TILE],dtype="<f4").tobytes())
                sizes.append(path.stat().st_size)
        out["layout"]={k:list(a.shape) for k,a in fields.items()}
        out["uncompressed_bytes"]=sum(a.nbytes for a in fields.values())
        out["tile_count"]=len(sizes)
        out["compressed_bytes"]=sum(sizes)
        out["tile_bytes"]={k:int(v) for k,v in zip(("min","median","p95","max"),
                           np.percentile(sizes,[0,50,95,100]))}
        phase("tile_encoding",start)
        out["status"]="success"
    except Exception as e:
        out["status"]="failed"
        out["error"]=repr(e)
        raise
    finally:
        save()
        print(json.dumps(out,indent=2),flush=True)
        shutil.rmtree(work,ignore_errors=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--region",choices=("regional","europe"),required=True)
    p.add_argument("--work",type=Path,required=True)
    p.add_argument("--report",type=Path,required=True)
    args=p.parse_args()
    run(args.region,args.work,args.report)
