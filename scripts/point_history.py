"""Roll first-day SILAM point data forward from previous successful Pages builds."""
import argparse
from datetime import date, datetime, timedelta
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

import netCDF4 as nc
import numpy as np
from hourly_weather import FIELDS, encode
from benchmark_silam import TAXA

TILE = 32
REGIONS = ('regional', 'europe')
SPECIES = ('birch', 'hazel')
HISTORY_DAYS = 7
LIMIT = 930_000_000  # Leave room for directories and manifests under the strict 950 MB check.


def read(path):
    return json.loads(path.read_text())


def geometry(m):
    return {k:m[k] for k in ('nx','ny','x0','y0','dx','dy','projection')}


def slices(ny, nx, side):
    for j in range(0,ny,side):
        for i in range(0,nx,side):
            yield f'{j//side}_{i//side}', slice(j,min(j+side,ny)), slice(i,min(i+side,nx))


def native_tiles(root, m, weather=False):
    """Extract +1 through +24, preserving the original field units and missing values."""
    ny,nx = m['ny'],m['nx']
    if weather:
        w=m['weather']
        assert w['format']=='i16le-gzip-v1' and w['missing']==-32768
        assert [(f['name'],f['scale'],f['offset']) for f in w['fields']]==[(k,v[3],0) for k,v in FIELDS.items()]
        a=np.empty((4,24,ny,nx),dtype='<i2')
        for key,y,x in slices(ny,nx,w['tile_size']):
            raw=gzip.decompress((root/w['path']/(key+'.bin.gz')).read_bytes())
            a[:,:,y,x]=np.frombuffer(raw,'<i2').reshape(4,len(m['times']),y.stop-y.start,x.stop-x.start)[:,:24]
        return a.reshape(-1,ny,nx)
    assert m['format']=='silam-f32-gzip-v2' and m['block_hours']==12
    a=np.empty((len(TAXA),3,24,ny,nx),dtype='<f4')
    for key,y,x in slices(ny,nx,m['tile_size']):
        for t,taxon in enumerate(TAXA):
            for h in (0,12):
                raw=gzip.decompress((root/taxon/f'{key}_{h}.bin.gz').read_bytes())
                a[t,:,h:h+12,y,x]=np.frombuffer(raw,'<f4').reshape(3,12,y.stop-y.start,x.stop-x.start)
    return a.reshape(-1,ny,nx)


def onset_fields(root, day, m):
    fields=np.full((2,m['ny'],m['nx']),np.nan,dtype='<f4')
    for i,name in enumerate(SPECIES):
        path=root/name/'manifest.json'
        if not path.exists(): continue
        meta=read(path)
        if any(meta.get(k)!=m[k] for k in ('nx','ny','x0','y0','dx','dy')): continue
        for d in meta['days']:
            if d['date']!=day: continue
            if d['state']=='pre-risk' and d['value']==0:
                fields[i]=0
            elif d.get('file'):
                data=gzip.decompress((path.parent/d['file']).read_bytes())
                fields[i]=np.frombuffer(data,'<f4').reshape(fields[i].shape)
    return fields


def backfill_weather(m,day,files):
    """Old Pages builds omitted hourly weather. Only try the short FMI retention window."""
    with tempfile.TemporaryDirectory() as work:
        path=files/f"{m['region']}-{day.day}.nc4" if files else Path(work)/'input.nc4'
        if not files:
            region=m['region']
            assert region in REGIONS
            url=('https://thredds.silam.fmi.fi/thredds/fileServer/'
                 f'silam_{region}_pollen_v6_1/files/SILAM-POLLEN-{region}_v6_1_{day:%Y%m%d}00.nc4')
            if m['source']!=url: raise ValueError('Unexpected SILAM source')
            subprocess.run(['curl','-fsSL','--max-time','600','-o',str(path),url],check=True)
        with nc.Dataset(path) as d:
            assert d._CoordinateModelRunDate==day.isoformat()+'T00:00:00Z'
            assert np.array_equal(d['time'][:24],3600*np.arange(1,25))
            for key,axis in [('x','rlon'),('y','rlat')]:
                assert np.allclose(d[axis][:],m[key+'0']+m['d'+key]*np.arange(m['n'+key]),rtol=0,atol=1e-5)
            fields=[]
            for name,(units,*_) in FIELDS.items():
                assert d[name].units in units and d[name].dimensions==('time','rlat','rlon')
                fields.append(encode(name,d[name][:24]))
            return np.concatenate(fields)


def save_tiles(dest, fields):
    dest.mkdir(parents=True,exist_ok=True)
    total=0
    for key,y,x in slices(*fields.shape[1:],TILE):
        data=gzip.compress(fields[:,y,x].tobytes(),compresslevel=5,mtime=0)
        (dest/(key+'.gz')).write_bytes(data)
        total+=len(data)
    return total


def snapshot_dates(m):
    first=datetime.fromisoformat(m['times'][0].replace('Z','+00:00'))
    assert first.hour==1 and first.minute==0
    assert [datetime.fromisoformat(t.replace('Z','+00:00')) for t in m['times'][:24]]==[
        first+timedelta(hours=h) for h in range(24)]
    return first.date()


def prior_sites():
    """Only read artifacts from successful main builds of this workflow."""
    repo='repos/{owner}/{repo}'
    endpoint=repo+'/actions/workflows/static-silam.yml/runs?branch=main&status=success&per_page=30'
    try:
        runs=json.loads(subprocess.check_output(['gh','api',endpoint]))['workflow_runs']
    except subprocess.CalledProcessError:
        print('::warning::History listing unavailable, publishing current forecast only')
        return
    seen=set()
    cutoff=(datetime.now().date()-timedelta(days=HISTORY_DAYS)).isoformat()
    for run in runs:
        day=run['created_at'][:10]
        if day<cutoff: break
        if day in seen: continue
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            try:
                subprocess.run(['gh','run','download',str(run['id']),'-n','github-pages','-D',work],check=True)
                with tarfile.open(folder/'artifact.tar') as tar:
                    for member in tar:
                        if member.isfile() and Path(member.name).parts[0] in ('forecast','history'):
                            tar.extract(member,folder,filter='data')
            except (subprocess.CalledProcessError,tarfile.TarError) as err:
                print('::warning::Cannot retrieve prior forecast',err)
                continue
            seen.add(day)
            yield folder
            index=folder/'history/index.json'
            if index.exists() and any(g['days'] for g in read(index).values()): break


def build(site, sources, files=None, reserve=None):
    target=site/'history'
    target.mkdir()
    grids={k:read(site/'forecast'/k/'manifest.json') for k in REGIONS}
    dates={k:snapshot_dates(m) for k,m in grids.items()}
    index={k:dict(grid=geometry(m),days={}) for k,m in grids.items()}
    for root in sources:
        prev=root/'history/index.json'
        old=read(prev) if prev.exists() else {}
        for region in REGIONS:
            items=index[region]['days']
            grid=index[region]['grid']
            today=dates[region]
            if region in old and old[region]['grid']==grid:
                for day,meta in old[region]['days'].items():
                    age=(today-date.fromisoformat(day)).days
                    source_day=root/'history'/region/day
                    if 1<=age<=HISTORY_DAYS and day not in items and source_day.is_dir():
                        shutil.copytree(source_day,target/region/day)
                        items[day]=meta
            folder=root/'forecast'/region
            if not (folder/'manifest.json').exists(): continue
            m=read(folder/'manifest.json')
            if m.get('region')!=region or m.get('format')!='silam-f32-gzip-v2' or geometry(m)!=grid: continue
            stamp=snapshot_dates(m)
            age=(today-stamp).days
            day=stamp.isoformat()
            if not 1<=age<=HISTORY_DAYS or day in items: continue
            dest=target/region/day
            meta=items[day]={}
            meta['pollen']=dict(size=save_tiles(dest/'pollen',native_tiles(folder,m)))
            if region=='regional':
                meta['onset']=dict(size=save_tiles(dest/'onset',onset_fields(folder.parent,day,m)))
            if 'weather' in m or age<=3:
                try:
                    weather=native_tiles(folder,m,True) if 'weather' in m else backfill_weather(m,stamp,files)
                    meta['weather']=dict(size=save_tiles(dest/'weather',weather))
                except (OSError,ValueError,AssertionError,subprocess.CalledProcessError) as err:
                    print(f'::warning::No hourly weather for {region} {day}: {err}')
            print(region,day,meta,flush=True)
    site_bytes=sum(p.stat().st_size for p in site.rglob('*') if p.is_file())
    reserve_bytes=(sum(p.stat().st_size for p in reserve.rglob('*') if p.is_file())
                   if reserve and reserve.exists() else 0)
    total=site_bytes+reserve_bytes
    # Drop oldest historical layers as necessary. Never change spatial or time resolution.
    for age in range(HISTORY_DAYS,0,-1):
        for kind in ('weather','pollen','onset'):
            if total<=LIMIT: break
            for region in REGIONS:
                day=(dates[region]-timedelta(days=age)).isoformat()
                day_meta=index[region]['days'].get(day,{})
                meta=day_meta.pop(kind,None)
                if meta:
                    shutil.rmtree(target/region/day/kind,ignore_errors=True)
                    total-=meta['size']
                    if not day_meta:
                        del index[region]['days'][day]
                        shutil.rmtree(target/region/day,ignore_errors=True)
    (target/'index.json').write_text(json.dumps(index))
    site_bytes=sum(p.stat().st_size for p in site.rglob('*') if p.is_file())
    print('Website payload including history and reserved station display data',total,
          'site bytes',site_bytes,'station reserve bytes',reserve_bytes)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('site',type=Path)
    parser.add_argument('--previous',type=Path,nargs='+')
    parser.add_argument('--files',type=Path)
    parser.add_argument('--reserve-dir',type=Path,
                        help='Payload to keep room for while evicting optional grid history')
    args=parser.parse_args()
    build(args.site,args.previous or prior_sites(),args.files,args.reserve_dir)
