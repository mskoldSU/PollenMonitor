"""Cross-check the user's location with physical-file NCSS and actual browser code."""
import json
import urllib.request
from metrics import *

def point_csv(key,lat,lon):
    url=('https://thredds.silam.fmi.fi/thredds/ncss/grid/'
         f'silam_{key}_pollen_v6_1/files/SILAM-POLLEN-{key}_v6_1_2026122800.nc4'
         f'?var={",".join(names)}&latitude={lat}&longitude={lon}&time=all&timeStride=1&accept=csv')
    path=cache/f'{lat}.csv'
    if not path.exists(): urllib.request.urlretrieve(url,path)
    rows=list(csv.reader(path.open()))
    header=[s.split('[')[0] for s in rows[0]]
    times=[np.datetime64(row[0].removesuffix('Z')) for row in rows[1:]]
    assert np.array_equal(times,np.datetime64('2026-12-28T00')+np.arange(1,len(times)+1))
    t,h,p,w=np.array([[float(r[header.index(n)]) for n in names] for r in rows[1:]]).T
    return np.array([t-273.15,100*h.clip(0,1),p*3600,w])

js=json.loads((cache/'js.json').read_text())
j,i=divmod(js['k'],750)
assert (j,i)==(361,217)
z=np.load(cache/'coords.npz')
assert abs(js['center']['lat']-z['lat'][j,i])<1e-6 and abs(js['center']['lng']-z['lon'][j,i])<1e-6
v,u=z['ij'][:,j,i]
d=open_run('europe',28)
tr=Transformer.from_crs(projection(d),4326,always_xy=True)
a=point_csv('regional',61.895,13.663)
b=0
corners=[]
for y in [int(v),int(v)+1]:
    for x in [int(u),int(u)+1]:
        lon,lat=tr.transform(d['rlon'][x],d['rlat'][y])
        w=(1-abs(x-u))*(1-abs(y-v))
        q=next(c for c in js['corners'] if c['k']==y*549+x)
        b=b+w*point_csv('europe',lat,lon)
        corners.append(dict(row=y,col=x,lat=lat,lon=lon,weight=w,viewer_weight=q['weight']))
save('corners',corners)
def five(a):
    t,h,p,w=a
    return np.array([t,h,vpd(t,h),p,w])
r=load('r',28)[:,:,j,i]
e=load('e',28)[:,:,j,i]
assert len(js['times'])==120 and np.all(np.diff(js['times'])==3600000)
assert js['transition']==js['times'][48]
rows=[]
for label,values,ref in [('NCSS regional',five(a),r),('NCSS Europe',five(b)[:,:72],e),
                         ('viewer regional',np.array(js['displayed'][:48]).T,r),
                         ('viewer Europe',np.array(js['interpolated'][:72]).T,e)]:
    rows.append(dict(method=label,**dict(zip(variables,abs(values-ref).max(axis=1)))))
save('verification',rows)
save('example_switch',[dict(variable=var,regional48=r[k,47],europe48=e[k,47],europe49=e[k,48],
     same_time=e[k,47]-r[k,47],step=e[k,48]-r[k,47],
     displayed48=js['displayed'][47][k],displayed49=js['displayed'][48][k]) for k,var in enumerate(variables)])
