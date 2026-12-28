"""Spatial averaging, timing sensitivity, and gridded output."""
from metrics import *

def diagnostics():
    rows=[]; shifts=[];wet=[]
    g=dict(np.load(cache/'terrain.npz'))
    for k,var in enumerate(variables):
        for d in days:
            r=load('r',d)[k]
            e=load('e',d)[k,:48]
            a=e-r
            for n in (1,5,10,25):
                # Exact tiling of 800 x 750, both fields averaged over identical footprints.
                m=a if n==1 else a.reshape(48,800//n,n,750//n,n).mean(axis=(2,4))
                item=dict(variable=var,run=d,block_cells=n,km=2.5*n,rmse=rms(m))
                for label,mask in [('rough',g['relief']>=100),('flat',g['relief']<25)]:
                    # Use centres to assign blocks. Even sizes use the NE of four central cells.
                    item[label]=rms(m[:,mask[n//2::n,n//2::n]])
                rows.append(item)
            for lag in (-2,-1,0,1,2):
                shifts.append(dict(variable=var,run=d,europe_offset_hours=lag,rmse=rms(e[2+lag:46+lag]-r[2:46])))
            if k==3:
                for cut in (.1,1,5):
                    rw,ew=r>=cut,e>=cut
                    wet.append(dict(run=d,threshold=cut,regional=rw.mean(),europe=ew.mean(),
                                    both=(rw&ew).mean(),either=(rw|ew).mean()))
        print('diagnostics',var,flush=True)
    save('block_means',rows);save('shifts',shifts);save('precip_events',wet)

def write_grid():
    src=open_run('regional',28)
    with nc.Dataset(out/'maps.nc','w') as ds:
        ds.title='SILAM Europe minus Northern Europe, 25-28 Dec 2026 00 UTC, +1 to +48 h'
        ds.description='Equal weights across four forecasts and 48 hours per forecast. Repeated valid times retained.'
        ds.source='FMI SILAM pollen regional and Europe v6.1'
        for axis in ['rlat','rlon']:
            ds.createDimension(axis,len(src[axis]))
            coord=ds.createVariable(axis,'f4',(axis,))
            coord[:]=src[axis][:]
            coord.units='degrees'
            coord.standard_name='grid_latitude' if axis=='rlat' else 'grid_longitude'
        crs=ds.createVariable('rotated_pole','i4')
        crs.setncatts({k:src['rp'].getncattr(k) for k in ['grid_mapping_name','grid_north_pole_latitude','grid_north_pole_longitude']})
        for i,k in enumerate(variables):
            data=np.load(cache/(k+'.npz'))
            for field in ('bias','rmse'):
                a=data[field]
                scale=[.001,.002,.00001,.001,.001][i]
                assert np.max(abs(a))<32766*scale
                v=ds.createVariable(k+'_'+field,'i2',('rlat','rlon'),compression='zlib',complevel=6)
                v.scale_factor=scale
                v.grid_mapping='rotated_pole'
                v.units=['degree_Celsius','%','kPa','mm h-1','m s-1'][i]
                v.long_name=k+' '+('mean signed difference' if field=='bias' else 'root mean square difference')
                v[:]=a
                assert np.max(abs(a-v[:]))<=scale*.50001

if __name__=='__main__':
    diagnostics()
    write_grid()
