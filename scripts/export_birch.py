"""Publish birch and hazel phenology grids for the static dashboard."""
import argparse, gzip, json
from pathlib import Path
from datetime import datetime, timezone, timedelta
import netCDF4 as nc
import numpy as np

def export(src,dest,species="birch"):
    files=list(src.glob(f"{species}-*.nc"))
    if len(files)!=1: raise ValueError("Expected one prediction NetCDF")
    dest.mkdir(parents=True,exist_ok=True)
    with nc.Dataset(files[0]) as ds:
        x=np.asarray(ds["rlon"][:],dtype=float); y=np.asarray(ds["rlat"][:],dtype=float)
        assert (len(x),len(y))==(750,800)
        dates=nc.num2date(ds["time"][:],ds["time"].units,"standard")
        dates=[d.strftime("%Y-%m-%d") for d in dates]
        first=ds.first_forecast_date
        indices=[i for i,d in enumerate(dates) if d>=first]
        if not indices: indices=[len(dates)-1]
        name="chill_days" if "chill_days" in ds.variables else "cumprob"
        var=ds[name]
        assert var.dimensions==("time","rlat","rlon"),var.dimensions
        entries=[]
        for i in indices:
            a=np.ma.asarray(var[i],dtype=np.float32).filled(np.nan)
            assert a.shape==(800,750) and np.isfinite(a).all()
            assert a.min()>=0 and a.max()<=(121 if name=="chill_days" else 1)
            raw=np.asarray(a,dtype="<f4").tobytes()
            filename=dates[i]+".bin.gz"
            with gzip.open(dest/filename,"wb",compresslevel=6) as f:f.write(raw)
            with gzip.open(dest/filename,"rb") as f:assert f.read()==raw
            entries.append(dict(date=dates[i],file=filename,min=float(a.min()),max=float(a.max())))
        meta=dict(format=f"{species}-grid-f32-gzip-v1",taxon=ds.taxon,variable=name,model=ds.model,
                  validation_domain=ds.validation_domain,generated=datetime.now(timezone.utc).isoformat(),
                  first_forecast_date=first,nx=len(x),ny=len(y),x0=float(x[0]),y0=float(y[0]),
                  dx=float((x[-1]-x[0])/(len(x)-1)),dy=float((y[-1]-y[0])/(len(y)-1)),
                  projection=dict(pole=26.7,centralLon=15),days=entries)
        (dest/"manifest.json").write_text(json.dumps(meta,indent=2)+"\n")
        print(species,"browser export:",name,len(entries),"days",sum(p.stat().st_size for p in dest.iterdir()),"bytes",flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--src",type=Path,required=True)
    p.add_argument("--dest",type=Path,required=True)
    p.add_argument("--species",choices=["birch","hazel"],default="birch")
    a=p.parse_args();export(a.src,a.dest,a.species)
