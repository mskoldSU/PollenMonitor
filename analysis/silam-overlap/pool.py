"""Combine equal-sized runs. Pool squared differences before taking square roots."""
from metrics import *

def subset(table,var,**filters):
    with (out/(table+'.csv')).open() as f:
        return [r for r in csv.DictReader(f) if r['variable']==var and
                all(r[k]==v for k,v in filters.items())]

def pool(rows,key):
    a=np.array([float(r[key]) for r in rows if r[key]])
    if len(a)==0: return ''
    return rms(a) if 'rmse' in key else a.mean()

summary=[];methods=[]
for v in variables:
    row=dict(variable=v)
    for name in ['mean','rmse','mae','regional_mean','europe_mean']:
        row[name]=pool(subset('overlap',v),name)
    for name in ['mean','rmse','order_rmse']:
        row['daily_'+name]=pool(subset('daily',v),name)
    for label in ['switch','regional_last_step','europe_evolution','same_time']:
        row[label+'_rmse']=pool(subset('transition',v,component=label),'rmse')
    summary.append(row)
    for method in ['raw','offset24','fade1','fade6','blend12']:
        rows=subset('extension',v,method=method)
        item=dict(variable=v,method=method)
        for key in ['step_rmse','daily_change_rmse','next_rmse','next_land_rmse','next_first6_rmse','next_daily_rmse']:
            item[key]=pool(rows,key)
        methods.append(item)
save('summary',summary)
save('methods',methods)
