"""Forecast-to-forecast sensitivity, using only data available at the switch."""
from metrics import *

def candidate(method,r,e,k):
    future=e[k,48:72]
    if method=='raw': return future
    if method=='blend12':
        # Alter the last 12 regional hours, leave +49 onward unchanged.
        w=np.arange(1,13,dtype='f4')[:,None,None]/12
        return np.concatenate([r[k,24:36],r[k,36:]+w*(e[k,36:48]-r[k,36:])])
    if method=='offset24':
        delta=np.mean(r[k,24:]-e[k,24:48],axis=0)
        a=future+delta
    else:
        n=6 if method=='fade6' else 1
        delta=np.mean(r[k,-n:]-e[k,48-n:48],axis=0)
        weight=np.maximum(0,1-np.arange(1,25,dtype='f4')/12)
        a=future+weight[:,None,None]*delta
    if k==1: return a.clip(0,100)
    if k in [3,4]: return np.maximum(a,0)
    return a

def test():
    rows=[]; thresholds=[];land=np.load(cache/'terrain.npz')['land']
    for d in days:
        r,e=load('r',d),load('e',d)
        future=load('r',d+1) if d<28 else None
        for method in ['raw','offset24','fade1','fade6','blend12']:
            blend=method=='blend12'
            t=candidate(method,r,e,0)
            h=candidate(method,r,e,1)
            for k,name in enumerate(variables):
                a=t if k==0 else h if k==1 else vpd(t,h) if k==2 else candidate(method,r,e,k)
                step=e[k,48]-a[-1] if blend else a[0]-r[k,-1]
                # Always assess the largest hourly change in the same 24-hour window.
                window=np.concatenate([a[11:] if blend else r[k,35:],
                                       e[k,48:60] if blend else a[:12]])
                peak=abs(np.diff(window,axis=0)).max(axis=0)
                cov=aggregate(a,k)
                original=daily('r',d,k,1) if blend else daily('e',d,k,2)
                if method=='raw': cov=original  # production aggregates VPD before regridding
                if k==0:
                    def chill(x): return (x>=0)&(x<=5)
                    thresholds.append(dict(run=d,method=method,day=2 if blend else 3,
                        chill_flip_land=(chill(cov)!=chill(original))[land].mean(),
                        gdd0_mae_land=abs(np.maximum(cov,0)-np.maximum(original,0))[land].mean(),
                        gdd35_mae_land=abs(np.maximum(cov-3.5,0)-np.maximum(original-3.5,0))[land].mean()))
                info=dict(variable=name,run=d,method=method,step_rmse=rms(step),
                          step_p95=np.quantile(abs(step),.95),window_peak_p95=np.quantile(peak,.95),
                          daily_change_rmse=rms(cov-original))
                if future is not None and not blend:
                    err=a-future[k,24:]
                    info.update(next_rmse=rms(err),next_first6_rmse=rms(err[:6]),
                                next_land_rmse=rms(err[:,land]),next_daily_rmse=rms(cov-daily('r',d+1,k,1)))
                rows.append(info)
                del window,a
            del t,h
        print('extension',d,flush=True)
    save('extension',rows)
    save('thresholds',thresholds)

if __name__=='__main__': test()
