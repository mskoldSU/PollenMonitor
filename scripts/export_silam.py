"""Publish native-grid hourly SILAM pollen tiles for a static browser viewer."""
import gzip
import json
import shutil
import subprocess
import time
from pathlib import Path
from datetime import datetime, timezone
import argparse
import numpy as np
import netCDF4 as nc
from benchmark_silam import latest, TAXA, TILE
from archive_weather import daily_weather
from hourly_weather import export_hourly

BLOCK = 12
EXPECTED = {"regional": (750,800,26.7,15), "europe": (549,459,30,0)}
PREFIXES = ("cnc_", "heatsum_", "poll_left_")

def export(region, work, dest, weather_dest=None, forecast_weather_dest=None,
           station_metadata=None, station_output=None):
    work.mkdir(parents=True, exist_ok=True)
    dest.mkdir(parents=True, exist_ok=True)
    url = latest(region)
    path = work / (region+".nc4")
    start = time.monotonic()
    try:
        subprocess.run(["curl","--fail","--location","--silent","--show-error",
                        "--retry","2","--connect-timeout","30","--max-time","1200",
                        "--output",str(path),url],check=True)
        download_seconds = time.monotonic()-start
        download_bytes = path.stat().st_size
        with nc.Dataset(path) as ds:
            v0 = ds["poll_left_POLLEN_"+TAXA[0]]
            td,yd,xd = v0.dimensions
            x,y = (np.asarray(ds[d][:],dtype=float) for d in (xd,yd))
            nx,ny = len(x),len(y)
            pole = ds[v0.grid_mapping]
            projection = dict(pole=float(pole.grid_north_pole_latitude),
                              centralLon=float((pole.grid_north_pole_longitude+360)%360-180))
            assert pole.grid_mapping_name == "rotated_latitude_longitude"
            assert np.isclose(getattr(pole,"north_pole_grid_longitude",0),0)
            assert np.allclose([nx,ny,projection["pole"],projection["centralLon"]],EXPECTED[region])
            dx,dy = (x[-1]-x[0])/(nx-1),(y[-1]-y[0])/(ny-1)
            assert np.allclose(x,x[0]+np.arange(nx)*dx,atol=1e-5,rtol=0)
            assert np.allclose(y,y[0]+np.arange(ny)*dy,atol=1e-5,rtol=0)
            tv=ds[td]
            dates=nc.num2date(tv[:],tv.units,getattr(tv,"calendar","standard"))
            assert len(dates)>0 and all((b-a).total_seconds()==3600 for a,b in zip(dates[:-1],dates[1:]))
            timestamps=[d.isoformat()+"Z" for d in dates]
            if station_metadata and station_metadata.is_file() and station_output:
                try:
                    from station_pollen_models import json_gzip, sample_silam, station_coordinates
                    stations = station_coordinates(json.loads(station_metadata.read_text()))
                    mask_name = "source-mask.json" if region == "regional" else "source-mask-europe.json"
                    mask_path = Path(__file__).resolve().parents[1] / mask_name
                    mask = json.loads(mask_path.read_text()) if mask_path.exists() else None
                    vintage = sample_silam(ds, region, url, stations, timestamps, projection, x, y,
                                           source_mask=mask)
                    json_gzip(station_output / f"{region}.json.gz", vintage)
                except Exception as error:
                    print(f"::warning::Station {region} pollen extraction failed: {error}", flush=True)
            if forecast_weather_dest is not None:
                for offset in range(len(dates)//24):
                    weather_file = daily_weather(ds, region, url, forecast_weather_dest/region, td, yd, xd, dates, projection, day_offset=offset)
                    if offset == 0 and weather_dest is not None:
                        weather_dest.mkdir(parents=True,exist_ok=True)
                        shutil.copy2(weather_file,weather_dest/weather_file.name)
            elif weather_dest is not None:
                daily_weather(ds, region, url, weather_dest, td, yd, xd, dates, projection)
            # One tile per taxon keeps downloads small. All three series remain hourly.
            units={}
            ranges={}
            tiles=[]
            for taxon in TAXA:
                fields=[]
                for prefix in PREFIXES:
                    name=prefix+"POLLEN_"+taxon
                    v=ds[name]
                    ix=[]; kept=[]
                    for d in v.dimensions:
                        if d in (td,yd,xd):
                            ix.append(slice(None));kept.append(d)
                        else:
                            assert prefix=="cnc_" and d in ds.variables and ds[d].ndim==1,(name,d)
                            levels=np.asarray(ds[d][:],dtype=float)
                            idx=int(np.argmin(abs(levels-12.5)))
                            assert np.isclose(levels[idx],12.5),(name,levels)
                            ix.append(idx)
                    assert set(kept)=={td,yd,xd},(name,v.dimensions)
                    a=np.ma.asarray(v[tuple(ix)],dtype=np.float32).filled(np.nan)
                    a=np.transpose(a,[kept.index(d) for d in (td,yd,xd)])
                    assert a.shape==(len(dates),ny,nx) and np.isfinite(a).any(),name
                    fields.append(a)
                    if prefix=="heatsum_":
                        ranges[name]=[float(np.nanmin(a)),float(np.nanmax(a))]
                    units[name]=getattr(v,"units","")
                folder=dest/taxon
                folder.mkdir(exist_ok=True)
                for j in range(0,ny,TILE):
                    for i in range(0,nx,TILE):
                        for start_hour in range(0,len(dates),BLOCK):
                            out=folder/f"{j//TILE}_{i//TILE}_{start_hour}.bin.gz"
                            hours=slice(start_hour,start_hour+BLOCK)
                            raw=b"".join(np.ascontiguousarray(a[hours,j:j+TILE,i:i+TILE],dtype="<f4").tobytes() for a in fields)
                            with gzip.open(out,"wb",compresslevel=6) as f:
                                f.write(raw)
                            with gzip.open(out,"rb") as f:
                                assert f.read()==raw
                            tiles.append(out.stat().st_size)
                del fields,a
            meta=dict(format="silam-f32-gzip-v2",region=region,source=url,
                      generated=datetime.now(timezone.utc).isoformat(),
                      nx=nx,ny=ny,x0=float(x[0]),y0=float(y[0]),dx=float(dx),dy=float(dy),
                      projection=projection,tile_size=TILE,block_hours=BLOCK,ranges=ranges,times=timestamps,
                      variables=list(PREFIXES),taxa=list(TAXA),units=units,
                      download_bytes=download_bytes,download_seconds=round(download_seconds,2),
                      compressed_bytes=sum(tiles),tile_count=len(tiles),
                      median_tile_bytes=int(np.median(tiles)),max_tile_bytes=max(tiles))
            meta["weather"] = export_hourly(ds, (td, yd, xd), dest, url)
            (dest/"manifest.json").write_text(json.dumps(meta,indent=2)+"\n")
            print(json.dumps({k:v for k,v in meta.items() if k!="times"},indent=2),flush=True)
    finally:
        path.unlink(missing_ok=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--region",choices=EXPECTED,required=True)
    p.add_argument("--work",type=Path,required=True)
    p.add_argument("--dest",type=Path,required=True)
    p.add_argument("--weather-dest",type=Path)
    p.add_argument('--forecast-weather-dest',type=Path)
    p.add_argument('--station-metadata',type=Path)
    p.add_argument('--station-output',type=Path)
    args=p.parse_args()
    export(args.region,args.work,args.dest,args.weather_dest,args.forecast_weather_dest,
           args.station_metadata,args.station_output)
