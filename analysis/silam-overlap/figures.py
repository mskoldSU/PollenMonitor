"""Generate maps, time series, and exports from the four-run statistics."""
from metrics import *
import matplotlib as mpl
mpl.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
from datetime import datetime,timedelta

ink='#152f42'
blue='#006b92'
orange='#ce522b'
mpl.rcParams.update({'text.color':ink,'axes.labelcolor':ink,'xtick.color':ink,
    'ytick.color':ink,'font.size':10,'axes.spines.top':False,'axes.spines.right':False,
    'axes.edgecolor':'#c3d1d6','axes.titleweight':'bold','axes.titlelocation':'left'})
z=dict(np.load(cache/'coords.npz'))
terrain=dict(np.load(cache/'terrain.npz'))
labels=['Temperature','Relative humidity','Vapour pressure deficit','Precipitation intensity','Wind speed']
figs=out/'figures'
figs.mkdir(exist_ok=True)
def near(lat,lon):
    return np.unravel_index(((z['lat']-lat)**2+((z['lon']-lon)*np.cos(np.deg2rad(lat)))**2).argmin(),(800,750))
sites={'Reported point':(361,217),'Stockholm':near(59.33,18.07),'Helsinki':near(60.17,24.94)}
for var,title in [('temperature','Temperature extreme'),('precipitation','Precipitation extreme'),('wind','Wind extreme')]:
    a=np.load(cache/(var+'.npz'))['run_rmse'][-1]
    sites[title]=np.unravel_index(a.argmax(),a.shape)

def header(fig,title,sub):
    fig.text(.055,.972,title,size=19,weight='bold',va='top')
    fig.text(.055,.936,sub,size=10.4,va='top')
def finish(fig,file,foot):
    fig.text(.055,.018,foot,fontsize=9,color='#426170')
    fig.savefig(figs/(file+'.png'),dpi=150)
    plt.close(fig)
def maps(day=None):
    levels=[(3,4),(8,12),(.05,.09),(.22,.8),(4,5)]
    for k,var in enumerate(variables):
        data=np.load(cache/(var+'.npz'))
        fig,axes=plt.subplots(1,2,figsize=(12,7.8))
        fig.subplots_adjust(left=.055,right=.97,top=.81,bottom=.15,wspace=.10)
        desc='25–28 December • four runs, 192 paired hours' if not day else f'{day} December • 48 paired hours'
        header(fig,labels[k]+'   /   '+units[k],desc+'   |   00 UTC starts, 2026   •   Northern Europe grid')
        for q,(ax,field) in enumerate(zip(axes,['bias','rmse'])):
            a=data[field] if not day else data['run_'+field][day-25]
            hi=levels[k][q]; lo=0 if q else -hi
            img=ax.imshow(a,origin='lower',vmin=lo,vmax=hi,cmap='magma' if q else 'RdBu_r',interpolation='nearest')
            ax.contour(terrain['land'],levels=[.5],colors='#566773' if not q else '#d3e2e8',linewidths=.32,alpha=.72)
            for lat,lon,tag in [(59.33,18.07,'Stockholm'),(60.17,24.94,'Helsinki'),(69.65,18.96,'Tromsø'),(59.91,10.75,'Oslo')]:
                j,i=near(lat,lon)
                ax.scatter(i,j,s=11,c='white',edgecolor=ink,lw=.7)
                ax.text(i+7,j+8,tag,fontsize=7.6,bbox=dict(facecolor='white',alpha=.8,edgecolor='none',pad=1))
            ax.scatter(217,361,marker='*',s=110,c='#ffdf55',edgecolor=ink,lw=.9)
            ax.set(xticks=[],yticks=[])
            ax.set_title(['Mean difference  ·  Europe − Northern Europe','Root mean square difference'][q],fontsize=12,pad=10)
            cb=fig.colorbar(img,ax=ax,orientation='horizontal',fraction=.044,pad=.035,aspect=40,
                            extend='max' if q else 'both')
            cb.ax.tick_params(labelsize=9)
        finish(fig,var+('' if not day else f'-{day}'),
               'Star = reported point   •   Rotated grid, north approximately up   •   Colour limits preserve detail. Triangles indicate clipped tails.')
def panels(keys,file,run_mode=False):
    fig,axes=plt.subplots(5,len(keys),figsize=(14,11),sharex=True,squeeze=False)
    fig.subplots_adjust(left=.075,right=.975,bottom=.09,top=.815,wspace=.23,hspace=.41)
    header(fig,'Reported point across runs' if run_mode else 'Paired forecasts   /   28 December 2026',
           'Forecast lead in hours from 00 UTC   •   Shading starts after the last regional value at +48 h. Europe continues through +60 h here.')
    fig.legend([Line2D([],[],c=blue,lw=2),Line2D([],[],c=orange,lw=2)],['Northern Europe','Europe at the regional cell'],
               loc='upper left',bbox_to_anchor=(.05,.919),frameon=False,ncol=2)
    for col,key in enumerate(keys):
        d=key if run_mode else 28
        j,i=sites['Reported point' if run_mode else key]
        r,e=[load(model,d)[:,:,j,i] for model in 're']
        title=f'{d} December' if run_mode else key
        axes[0,col].set_title(f"{title}  ·  {z['lat'][j,i]:.2f}° N, {z['lon'][j,i]:.2f}° E" if not run_mode else title,fontsize=10,pad=11)
        for k,ax in enumerate(axes[:,col]):
            ax.axvspan(48,60,color='#e7eef0')
            ax.grid(color='#e1e9ed',lw=.6)
            ax.set_axisbelow(True)
            for a,c in [(e[k,:60],orange),(r[k],blue)]:
                ax.plot(np.arange(1,len(a)+1),a,c=c,lw=1.6)
            if k in [2,3,4]: ax.set_ylim(bottom=0,top=max(ax.get_ylim()[1],.001))
            if k==1: ax.set_ylim(top=101)
            if col==0: ax.set_ylabel(['Temp. (°C)','RH (%)','VPD (kPa)','Precip. (mm/h)','Wind (m/s)'][k])
            ax.yaxis.set_major_locator(MaxNLocator(4))
            ax.tick_params(labelsize=8)
            ax.set(xticks=[1,12,24,36,48,60],xlim=(1,60))
    finish(fig,file,'Each panel uses its own vertical scale. Values are from the native files before viewer rounding. All times are UTC.')
def series():
    rows=[];summary=[]
    for site,(j,i) in sites.items():
        for d in days:
            r,e=[load(model,d)[:,:,j,i] for model in 're']
            for k,name in enumerate(variables):
                summary.append(dict(site=site,run=d,variable=name,row=j,col=i,lat=z['lat'][j,i],lon=z['lon'][j,i],
                    **stats(e[k,:48]-r[k]),step=e[k,48]-r[k,47],gap48=e[k,47]-r[k,47]))
            for h in range(72):
                row=dict(site=site,run=d,lead=h+1,valid_utc=(datetime(2026,12,d)+timedelta(hours=h+1)).isoformat()+'Z')
                for k,name in enumerate(variables):
                    row['regional_'+name]=r[k,h] if h<48 else ''
                    row['europe_'+name]=e[k,h]
                rows.append(row)
    save('series',rows);save('sites',summary)
def profiles():
    rows=list(csv.DictReader((out/'diurnal.csv').open()))
    fig,axes=plt.subplots(5,2,figsize=(11,11),sharex=True)
    fig.subplots_adjust(left=.12,right=.96,bottom=.08,top=.835,wspace=.24,hspace=.35)
    header(fig,'Differences by UTC hour','25–28 December 2026   •   Eight forecast samples per hour and cell, including repeated valid times')
    for col,label in enumerate(['Signed mean   /   Europe − Northern Europe','Root mean square difference']):
        axes[0,col].set_title(label,fontsize=11)
    for k,var in enumerate(variables):
        data=sorted([row for row in rows if row['variable']==var],key=lambda row:int(row['utc']))
        for col,ax in enumerate(axes[k]):
            ax.grid(color='#e1e9ed',lw=.6)
            ax.set(xticks=[0,4,8,12,16,20,23],xlim=(0,23))
            if col==0:
                ax.axhline(0,color='#9aacb7',lw=.8)
                ax.set_ylabel(['Temp. (°C)','RH (pp)','VPD (kPa)','Precip. (mm/h)','Wind (m/s)'][k])
            for label,c in ([('land','#268067'),('sea',blue),('mean',ink)] if col==0 else [('rmse',ink)]):
                ax.plot([float(row[label]) for row in data],color=c,label=label,lw=1.7)
            ax.yaxis.set_major_locator(MaxNLocator(4))
            ax.tick_params(labelsize=9)
    fig.legend(axes[0,0].get_lines()[1:],['Land','Sea','All cells'],loc='upper left',bbox_to_anchor=(.05,.919),frameon=False,ncol=3)
    finish(fig,'diurnal','All runs start at midnight UTC. Hour of day and lead hour modulo 24 cannot be separated in this sample.')

if __name__=='__main__':
    maps(); maps(28)
    panels(list(sites)[:3],'locations')
    panels(list(sites)[3:],'extremes')
    panels(days,'example',True)
    series();profiles()
