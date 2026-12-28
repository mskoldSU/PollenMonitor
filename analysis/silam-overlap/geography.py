"""Coast distance and elevation context. Inputs and resolutions in README."""
import rasterio
from rasterio.features import rasterize
from rasterio.transform import from_origin
import shapefile
from scipy.ndimage import distance_transform_edt, gaussian_filter
from prepare import *

def context():
    z=np.load(cache/'coords.npz')
    x,y=z['x'],z['y']
    # Include 50 km beyond the edge for distance estimates.
    step=.0225
    X,Y=np.meshgrid(x[0]+step*np.arange(-20,len(x)+20),y[0]+step*np.arange(-20,len(y)+20))
    d=open_run('regional',28)
    lon,lat=Transformer.from_crs(projection(d),4326,always_xy=True).transform(X,Y)
    a,b=np.floor(lon.min()),np.ceil(lat.max())
    shp=shapefile.Reader(str(cache/'land.zip'))
    mask=rasterize(((s.__geo_interface__,1) for s in shp.iterShapes()),
                   out_shape=(int((b-lat.min())*100)+1,int((lon.max()-a)*100)+1),
                   transform=from_origin(a,b,.01,.01),dtype='uint8')
    land=mask[((b-lat)*100).astype(int),((lon-a)*100).astype(int)]>0
    dist=2.502*(distance_transform_edt(land)+distance_transform_edt(~land))
    with rasterio.open(cache/'wc2.1_2.5m_elev.tif') as src:
        i,j=rasterio.transform.rowcol(src.transform,lon,lat)
        elev=src.read(1)[i,j].reshape(land.shape).astype(float)
        valid=(elev!=src.nodata)&land
    elev[~valid]=0
    # Weighted local SD of elevation with ~5 km Gaussian sigma.
    def smooth(a):
        return gaussian_filter(a.astype(float),2)
    weight=np.maximum(smooth(valid),1e-8)
    mean=smooth(elev)/weight
    relief=np.sqrt(np.maximum(0,smooth(elev**2)/weight-mean**2))
    anomaly=elev-mean
    for v in [elev,relief,anomaly]: v[~valid]=np.nan
    fields=dict(land=land,distance=dist,elevation=elev,relief=relief,anomaly=anomaly)
    np.savez(cache/'terrain.npz',**{k:v[20:-20,20:-20] for k,v in fields.items()})
    print({k:v[381,237] for k,v in fields.items()})

if __name__=='__main__':
    context()
