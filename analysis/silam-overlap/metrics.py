"""Model agreement statistics. Equal cell-hour weights. Europe minus Northern Europe."""
from prepare import *
import csv
from itertools import pairwise

days=[25,26,27,28]
def load(k,d,maxima=False):
    return np.load(cache/(f'{k}{d}'+('-max' if maxima else '')+'.npy'),mmap_mode='r')

def save(name,rows):
    with (out/(name+'.csv')).open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0],lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k:f'{v:.8g}' if isinstance(v,(float,np.floating)) else v for k,v in row.items()})

def rms(x):
    return np.sqrt(np.mean(np.square(x),dtype=float))

def stats(x):
    return dict(mean=x.mean(dtype=float),rmse=rms(x),mae=abs(x).mean(dtype=float))

def corr(x,y):
    return np.corrcoef(x.ravel(),y.ravel())[0,1]

def aggregate(a,k):
    if k==2: return a.max(axis=0)
    if k==3: return a.sum(axis=0)
    return a.mean(axis=0)

def daily(model,d,k,block):
    if k==2: return load(model,d,True)[block]
    return aggregate(load(model,d)[k,block*24:block*24+24],k)

def groups(g):
    land=g['land']
    near=g['distance']<=10
    inland=land&(g['distance']>25)
    return {'land':land,'sea':~land,'land_0_10km':land&near,'sea_0_10km':~land&near,
            'sea_over25km':~land&(g['distance']>25),'inland_over25km':inland,
            'inland_under200m':inland&(g['elevation']<200),
            'inland_200_600m':inland&(g['elevation']>=200)&(g['elevation']<600),
            'inland_above600m':inland&(g['elevation']>=600),
            'inland_relief_under25m':inland&(g['relief']<25),
            'inland_relief_25_100m':inland&(g['relief']>=25)&(g['relief']<100),
            'inland_relief_above100m':inland&(g['relief']>=100),
            'inland_valley':inland&(g['anomaly']<-100),'inland_ridge':inland&(g['anomaly']>100)}

def summaries():
    terrain=dict(np.load(cache/'terrain.npz'))
    masks=groups(terrain)
    overall,byhour,spatial,byday,stability,transition,diurnal=[],[],[],[],[],[],[]
    for k,var in enumerate(variables):
        print(var,flush=True)
        meta=dict(variable=var,unit=units[k])
        means=[]; squares=[];first=[];second=[];clock=[];clock2=[]
        for d in days:
            info=dict(**meta,run=d)
            r=load('r',d)[k]
            e=load('e',d)[k]
            diff=e[:48]-r
            mu=diff.mean(axis=0,dtype=float)
            means.append(mu)
            squares.append(np.square(diff).mean(axis=0,dtype=float))
            first.append(diff[:24].mean(axis=0))
            second.append(diff[24:].mean(axis=0))
            clock.append((diff[:24]+diff[24:])*.5)
            clock2.append(((diff[:24]**2+diff[24:]**2)*.5).mean(axis=(1,2)))
            overall.append(dict(**info,**stats(diff),regional_mean=r.mean(dtype=float),
                                europe_mean=e[:48].mean(dtype=float),p95_abs=np.quantile(abs(diff),.95)))
            for h,a in enumerate(diff):
                byhour.append(dict(**info,lead=h+1,utc=(h+1)%24,**stats(a)))
            for block in (0,1):
                a=daily('e',d,k,block)
                b=daily('r',d,k,block)
                byday.append(dict(variable=var,run=d,day=block+1,**stats(a-b),regional_mean=b.mean(),
                                  europe_mean=a.mean(),order_rmse=rms(a-aggregate(e[24*block:24*(block+1)],k))))
            # Separate the step into concurrent disagreement and one hour of European evolution.
            for label,a in [('same_time',diff[-1]),('europe_evolution',e[48]-e[47]),
                            ('switch',e[48]-r[47]),('regional_last_step',r[47]-r[46])]:
                transition.append(dict(**info,component=label,**stats(a),p95_abs=np.quantile(abs(a),.95)))
        bias=np.mean(means,axis=0)
        mse=np.mean(squares,axis=0)
        error=np.sqrt(mse)
        np.savez(cache/(var+'.npz'),bias=bias,rmse=error,run_bias=means,run_rmse=np.sqrt(squares))
        for label,mask in masks.items():
            spatial.append(dict(**meta,group=label,cells=mask.sum(),mean=bias[mask].mean(),
                                rmse=np.sqrt(mse[mask].mean()),local_abs_bias=abs(bias[mask]).mean()))
        profile=np.mean(clock,axis=0)
        amp=profile.max(axis=0)-profile.min(axis=0)
        for h,a in enumerate(profile):
            diurnal.append(dict(**meta,utc=(h+1)%24,mean=a.mean(),rmse=np.sqrt(np.mean(clock2,axis=0)[h]),
                                land=a[terrain['land']].mean(),sea=a[~terrain['land']].mean()))
        # Compare spatial patterns of daily local differences, distinguishing shared valid times.
        stability.append(dict(**meta,bias_energy_fraction=np.mean(bias**2)/mse.mean(),
             median_cell_rmse=np.median(error),p95_cell_rmse=np.quantile(error,.95),
             p95_abs_cell_bias=np.quantile(abs(bias),.95),
             r_first_vs_second=np.mean([corr(a,b) for a,b in zip(first,second)]),
             r_next_run_day1=np.mean([corr(a,b) for a,b in pairwise(first)]),
             r_same_valid_day=np.mean([corr(a,b) for a,b in zip(second,first[1:])]),
             median_hourly_range=np.median(amp),p95_hourly_range=np.quantile(amp,.95),
             r_first_last_clock=corr(clock[0]-means[0],
                                   clock[-1]-means[-1])))
        del clock,profile
    for name,rows in zip(['overlap','by_lead','terrain','daily','stability','transition','diurnal'],
                        [overall,byhour,spatial,byday,stability,transition,diurnal]):
        save(name,rows)

if __name__=='__main__': summaries()
