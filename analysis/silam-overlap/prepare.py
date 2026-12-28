"""From repo root: python analysis/silam-overlap/prepare.py 28 (repeat for 25–27)."""
import sys
from pathlib import Path
import netCDF4 as nc
import numpy as np
from pyproj import CRS, Transformer
from scipy.ndimage import map_coordinates
from scipy.interpolate import RegularGridInterpolator

sys.path.insert(0,'scripts')
from backfill_temperature import transform

cache=Path('.overlap-cache')
out=Path(__file__).parent
variables=['temperature','humidity','vpd','precipitation','wind']
units=['°C','pp','kPa','mm/h','m/s']
names=['temp_2m','relat_humid_2m','prec_rate','windspeed_10m']
def vpd(t,h):
    return .6108*np.exp(17.27*t/(t+237.3))*(1-h/100)

def grid(d):
    pole=d['rp']
    return (d['rlon'][:].data.astype(float),d['rlat'][:].data.astype(float),
            float(pole.grid_north_pole_latitude),float(pole.grid_north_pole_longitude)+180)

def open_run(key,day):
    d=nc.Dataset(cache/f'{key}-{day}.nc4')
    assert d._CoordinateModelRunDate==f'2026-12-{day}T00:00:00Z'
    t=d['time']
    assert t.units==f'seconds since 2026-12-{day} 00:00:00 UTC'
    assert np.array_equal(t[:],3600*np.arange(1,1+(48 if key=='regional' else 120)))
    assert [d[n].units for n in names]==['K','frac.','kg/m2s','m/s']
    assert d['prec_rate'].cell_methods=='time: mean'
    return d

def projection(d):
    return CRS.from_cf({k:d['rp'].getncattr(k) for k in d['rp'].ncattrs()})

def read(d,n,h):
    a=np.ma.filled(d[n][h],np.nan).astype(float)
    assert np.isfinite(a).all()
    if n=='temp_2m': return a-273.15
    if n=='relat_humid_2m':
        assert -.05<=a.min()<=a.max()<=1.05
        return np.clip(a,0,1)*100
    return a*(3600 if n=='prec_rate' else 1)

def prepare(day):
    r,e=[open_run(k,day) for k in ['regional','europe']]
    x,y,*_=grid(r)
    sx,sy,*_=grid(e)
    X,Y=np.meshgrid(x,y)
    lon,lat=Transformer.from_crs(projection(r),4326,always_xy=True).transform(X,Y)
    u,v=Transformer.from_crs(4326,projection(e),always_xy=True).transform(lon,lat)
    # Continuous indices on actual stored axes, including float32 spacing variations.
    assert sx.min()<=u.min()<=u.max()<=sx.max() and sy.min()<=v.min()<=v.max()<=sy.max()
    ij=np.array([np.interp(v,sy,np.arange(len(sy))),np.interp(u,sx,np.arange(len(sx)))])
    def sample(a):
        return map_coordinates(a,ij,order=1,mode='constant',cval=np.nan)
    ys,xs,points=transform(grid(r),grid(e))
    def operational(a):
        return RegularGridInterpolator((sy[ys],sx[xs]),a[ys,xs])(points)
    print(day,'max degrees',np.max(abs(points-np.stack([v,u],axis=-1))))
    if day==28:
        np.savez(cache/'coords.npz',lon=lon,lat=lat,x=x,y=y,ij=ij)
        a,b=Transformer.from_crs(4326,projection(r),always_xy=True).transform(13.663,61.895)
        j,i=np.argmin(abs(y-b)),np.argmin(abs(x-a))
        print('example',j,i,lat[j,i],lon[j,i],ij[:,j,i])
    else:
        z=np.load(cache/'coords.npz')
        assert np.array_equal(z['ij'],ij) and np.array_equal(z['lat'],lat)
    # Disk-backed arrays indexed by variable, forecast hour, regional row and column.
    for key,d,n in [('r',r,48),('e',e,72)]:
        data=np.lib.format.open_memmap(cache/f'{key}{day}.npy','w+',dtype='f4',shape=(5,n,len(y),len(x)))
        daily=[]
        for h in range(n):
            t,rh,p,w=[read(d,name,h) for name in names]
            if h%24==0: peak=vpd(t,rh)
            else: np.maximum(peak,vpd(t,rh),out=peak)
            if h%24==23: daily.append(sample(peak) if key=='e' else peak)
            if key=='e':
                original=(t,rh,p,w)
                t,rh,p,w=map(sample,original)
                if day==28 and h in (0,23,47,48):
                    print('lead',h+1,'max bilinear errors',
                          [float(abs(operational(a)-b).max()) for a,b in zip(original,(t,rh,p,w))])
            for k,field in enumerate([t,rh,vpd(t,rh),p,w]):
                data[k,h]=field
        np.save(cache/f'{key}{day}-max.npy',np.array(daily,dtype='f4'))
        del data
    (cache/f'done{day}').touch()

if __name__=='__main__':
    prepare(int(sys.argv[1]))
