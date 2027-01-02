"""Roll first-day SILAM point data forward from previous successful Pages builds."""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

import numpy as np
from benchmark_silam import TAXA

TILE = 32
REGIONS = ('regional', 'europe')
SPECIES = ('birch', 'hazel')
HISTORY_DAYS = 7
HISTORY_FORMAT = 'silam-daily-map-history-v1'
LIMIT = 930_000_000  # Leave room for directories and manifests under the strict 950 MB check.


def read(path):
    return json.loads(path.read_text())


def geometry(m):
    return {k:m[k] for k in ('nx','ny','x0','y0','dx','dy','projection')}


def slices(ny, nx, side):
    for j in range(0,ny,side):
        for i in range(0,nx,side):
            yield f'{j//side}_{i//side}', slice(j,min(j+side,ny)), slice(i,min(i+side,nx))


def field_ranges(fields):
    names=('cnc_mean','heatsum_eod','poll_left_eod')
    result={}
    for field,name in enumerate(names):
        values=fields[field::3]
        finite=values[np.isfinite(values)]
        result[name]=[float(finite.min()),float(finite.max())] if finite.size else [None,None]
    return result


def native_tiles(root, m, weather=False):
    """Read one daily 3-field map grid for each taxon, migrating old hourly runs."""
    ny,nx = m['ny'],m['nx']
    if weather:
        raise ValueError('Hourly weather is no longer copied to Pages history')
    out=np.full((len(TAXA)*3,ny,nx),np.nan,dtype='<f4')
    if m['format']=='silam-daily-f32-gzip-v1':
        day=m['days'][0]['date']
        for taxon_index,taxon in enumerate(TAXA):
            for key,y,x in slices(ny,nx,TILE):
                path=root/'days'/day/taxon/f'{key}.bin.gz'
                raw=gzip.decompress(path.read_bytes())
                out[taxon_index*3:(taxon_index+1)*3,y,x]=np.frombuffer(
                    raw,'<f4').reshape(3,y.stop-y.start,x.stop-x.start)
        return out
    assert m['format']=='silam-f32-gzip-v2' and m['block_hours']==12
    a=np.empty((len(TAXA),3,24,ny,nx),dtype='<f4')
    for key,y,x in slices(ny,nx,m['tile_size']):
        for t,taxon in enumerate(TAXA):
            for h in (0,12):
                raw=gzip.decompress((root/taxon/f'{key}_{h}.bin.gz').read_bytes())
                a[t,:,h:h+12,y,x]=np.frombuffer(raw,'<f4').reshape(3,12,y.stop-y.start,x.stop-x.start)
    for taxon_index in range(len(TAXA)):
        concentration=a[taxon_index,0]
        valid=np.isfinite(concentration)
        counts=valid.sum(axis=0)
        means=np.full((ny,nx),np.nan,dtype='<f4')
        np.divide(np.where(valid,concentration,0).sum(axis=0,dtype=np.float64),counts,
                  out=means,where=counts>0,casting='unsafe')
        out[taxon_index*3]=means
        out[taxon_index*3+1]=a[taxon_index,1,-1]
        out[taxon_index*3+2]=a[taxon_index,2,-1]
    return out


def migrate_hourly_history(source, dest, grid):
    """Convert old 9 x 24 history files to one 9-plane daily map tile."""
    total=0
    all_fields=np.full((9,grid['ny'],grid['nx']),np.nan,dtype='<f4')
    for key,y,x in slices(grid['ny'],grid['nx'],TILE):
        old=gzip.decompress((source/(key+'.gz')).read_bytes())
        hourly=np.frombuffer(old,'<f4').reshape(9,24,y.stop-y.start,x.stop-x.start)
        daily=np.full((9,y.stop-y.start,x.stop-x.start),np.nan,dtype='<f4')
        for taxon in range(3):
            concentration=hourly[taxon*3]
            valid=np.isfinite(concentration)
            counts=valid.sum(axis=0)
            np.divide(np.where(valid,concentration,0).sum(axis=0,dtype=np.float64),counts,
                      out=daily[taxon*3],where=counts>0,casting='unsafe')
            daily[taxon*3+1]=hourly[taxon*3+1,23]
            daily[taxon*3+2]=hourly[taxon*3+2,23]
        all_fields[:,y,x]=daily
        dest.mkdir(parents=True,exist_ok=True)
        data=gzip.compress(daily.tobytes(),compresslevel=5,mtime=0)
        (dest/(key+'.gz')).write_bytes(data)
        total+=len(data)
    return total,field_ranges(all_fields)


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


def save_tiles(dest, fields):
    dest.mkdir(parents=True,exist_ok=True)
    total=0
    for key,y,x in slices(*fields.shape[1:],TILE):
        data=gzip.compress(fields[:,y,x].tobytes(),compresslevel=5,mtime=0)
        (dest/(key+'.gz')).write_bytes(data)
        total+=len(data)
    return total


def snapshot_dates(m):
    if m.get('format')=='silam-daily-f32-gzip-v1':
        if not m.get('days'): raise ValueError('Daily SILAM manifest has no forecast days')
        return date.fromisoformat(m['days'][0]['date'])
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
    for value in index.values(): value['format']=HISTORY_FORMAT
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
                        dest_day=target/region/day
                        migrated={}
                        if meta.get('pollen'):
                            if old[region].get('format')==HISTORY_FORMAT:
                                shutil.copytree(source_day/'pollen',dest_day/'pollen')
                                migrated['pollen']=meta['pollen']
                                migrated['ranges']=meta.get('ranges')
                            else:
                                size,ranges=migrate_hourly_history(source_day/'pollen',dest_day/'pollen',grid)
                                migrated['pollen']={'size':size,'format':'daily-f32-gzip-v1'}
                                migrated['ranges']=ranges
                        if meta.get('onset'):
                            shutil.copytree(source_day/'onset',dest_day/'onset')
                            migrated['onset']=meta['onset']
                        if migrated:
                            migrated['model_run_utc']=meta.get(
                                'model_run_utc',datetime.combine(date.fromisoformat(day),time(),timezone.utc).isoformat())
                            migrated['source']=meta.get('source','legacy SILAM run')
                            items[day]=migrated
            folder=root/'forecast'/region
            if not (folder/'manifest.json').exists(): continue
            m=read(folder/'manifest.json')
            if m.get('region')!=region or m.get('format') not in ('silam-daily-f32-gzip-v1','silam-f32-gzip-v2') or geometry(m)!=grid: continue
            stamp=snapshot_dates(m)
            age=(today-stamp).days
            day=stamp.isoformat()
            if not 1<=age<=HISTORY_DAYS or day in items: continue
            dest=target/region/day
            run=m.get('model_run_utc',datetime.combine(stamp,time(),timezone.utc).isoformat())
            fields=native_tiles(folder,m)
            meta=items[day]={'model_run_utc':run,'source':m.get('source','legacy SILAM run'),
                             'ranges':field_ranges(fields)}
            meta['pollen']=dict(size=save_tiles(dest/'pollen',fields),
                                format='daily-f32-gzip-v1')
            if region=='regional':
                meta['onset']=dict(size=save_tiles(dest/'onset',onset_fields(folder.parent,day,m)))
            print(region,day,meta,flush=True)
    site_bytes=sum(p.stat().st_size for p in site.rglob('*') if p.is_file())
    reserve_bytes=(sum(p.stat().st_size for p in reserve.rglob('*') if p.is_file())
                   if reserve and reserve.exists() else 0)
    total=site_bytes+reserve_bytes
    # Drop only the oldest optional pollen map history if the Pages size ceiling
    # requires it. Daily M7 history and permanent station archives are preserved.
    for age in range(HISTORY_DAYS,0,-1):
        if total<=LIMIT: break
        for region in REGIONS:
            day=(dates[region]-timedelta(days=age)).isoformat()
            day_meta=index[region]['days'].get(day,{})
            meta=day_meta.pop('pollen',None)
            if meta:
                shutil.rmtree(target/region/day/'pollen',ignore_errors=True)
                total-=meta['size']
                if not day_meta:
                    del index[region]['days'][day]
                    shutil.rmtree(target/region/day,ignore_errors=True)
    if total>LIMIT:
        raise RuntimeError(f'Required Pages data including daily M7 and station archives exceeds size limit: {total:,} > {LIMIT:,}')
    (target/'index.json').write_text(json.dumps(index))
    site_bytes=sum(p.stat().st_size for p in site.rglob('*') if p.is_file())
    if site_bytes+reserve_bytes>LIMIT:
        raise RuntimeError(f'Required Pages data including daily M7 and station archives exceeds size limit: {site_bytes+reserve_bytes:,} > {LIMIT:,}')
    print('Website payload including history and reserved station display data',site_bytes+reserve_bytes,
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
