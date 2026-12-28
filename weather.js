'use strict';
const weatherVars=['temp_2m','relat_humid_2m','prec_rate','windspeed_10m'];
const hourMs=3600000;
const fadeHours=12;

function weatherValues([t,rh,precip,wind]){
 const vpd=t===null||rh===null?null:0.6108*Math.exp(17.27*t/(t+237.3))*(1-rh/100);
 return [t,rh,vpd,precip,wind];
}

function weatherSeries(times,values,run){
 if(!times.length||times.some((t,i)=>t!==run+(i+1)*hourMs))
  throw Error('Inconsistent forecast timestamps');
 return {times,values,run};
}

async function weatherCell(m,k){
 const w=m.weather;
 if(w?.format!=='i16le-gzip-v1'||w.fields.map(f=>f.name).join()!==weatherVars.join())
  throw Error('Hourly weather missing from snapshot');
 const size=w.tile_size,x=k%m.nx,y=Math.floor(k/m.nx);
 const i=Math.floor(x/size),j=Math.floor(y/size);
 const width=Math.min(size,m.nx-i*size),height=Math.min(size,m.ny-j*size);
 const n=m.times.length,area=width*height,offset=y%size*width+x%size;
 const url='./forecast/'+m.region+'/'+w.path+'/'+j+'_'+i+'.bin.gz';
 const data=await binaryGrid(url,area*n*8);
 const values=m.times.map((_,h)=>w.fields.map(({scale,offset:b},v)=>{
  const raw=data.getInt16(2*((v*n+h)*area+offset),true);
  return raw===w.missing?null:raw*scale+b;
 }));
 return weatherSeries(m.times.map(Date.parse),values,Date.parse(w.run));
}

function geographicCell(m,k){
 const rad=Math.PI/180,p=m.projection.pole*rad;
 const a=(m.x0+k%m.nx*m.dx)*rad,b=(m.y0+Math.floor(k/m.nx)*m.dy)*rad;
 const lat=Math.asin(Math.sin(p)*Math.sin(b)+Math.cos(p)*Math.cos(b)*Math.cos(a));
 const lon=Math.atan2(Math.cos(b)*Math.sin(a),Math.sin(p)*Math.cos(b)*Math.cos(a)-Math.cos(p)*Math.sin(b));
 return {lat:lat/rad,lng:m.projection.centralLon+lon/rad};
}

function neighbors(m,p){
 const [x,y]=rotatedPoint(m,p),u=(x-m.x0)/m.dx,v=(y-m.y0)/m.dy;
 if(!(u>=0&&v>=0&&u<=m.nx-1&&v<=m.ny-1))throw Error('Outside European grid');
 const result=[];
 for(const j of new Set([Math.floor(v),Math.ceil(v)])){
  for(const i of new Set([Math.floor(u),Math.ceil(u)])){
   result.push({k:j*m.nx+i,weight:(1-Math.abs(i-u))*(1-Math.abs(j-v))});
  }
 }
 return result;
}

async function extendWeather(base,m,p,load){
 const cells=neighbors(m,p);
 const grids=await Promise.all(cells.map(c=>load(c.k)));
 const {run,times}=grids[0],last=base.times.at(-1);
 if(grids.some(g=>g.run!==run||g.times.length!==times.length))
  throw Error('European run changed during retrieval');
 const start=times.findIndex(t=>t>last);
 if(start<0||times[start]!==last+hourMs)throw Error('No contiguous European extension');
 function interpolate(h){
  return weatherVars.map((_,v)=>{
   let sum=0;
   for(let i=0;i<cells.length;i++){
    const value=grids[i].values[h][v];
    if(!Number.isFinite(value))return null;
    sum+=value*cells[i].weight;
   }
   return sum;
  });
 }
 // Compare the two models at the same final regional hour, after interpolation.
 // Without a valid pair, keep the European field unadjusted. Never fill gaps.
 const anchor=start>0&&times[start-1]===last?interpolate(start-1):[];
 const offsets=base.values.at(-1).map((value,v)=>
  v!==2&&Number.isFinite(value)&&Number.isFinite(anchor[v])?value-anchor[v]:null);
 const extension=times.slice(start);
 const raw=extension.map((_,i)=>interpolate(start+i));
 const extra=raw.map((row,i)=>{
  const weight=1-(extension[i]-last)/(fadeHours*hourMs);
  if(weight<=0)return row;
  return row.map((value,v)=>{
   if(value===null||offsets[v]===null)return value;
   const adjusted=value+weight*offsets[v];
   if(v===1)return Math.max(0,Math.min(100,adjusted));
   if(v===3)return Math.max(0,adjusted);
   return adjusted;
  });
 });
 return {...base,times:base.times.concat(extension),values:base.values.concat(extra),
         rawValues:base.values.concat(raw),offsets,
         transition:times[start],europeRun:run};
}

function liveWeather(key,p,pollenEnd){
 const url=query(weatherVars,undefined,p,key);
 return cached(url+"#"+pollenEnd,async()=>{
  const {text,run}=await read(url,AbortSignal.timeout(45000),true);
  if(!/^[0-9]{10}$/.test(run))throw Error('Missing live run identifier');
  const columns=csvRows(text)[0];
  const units=['K','frac.','kg/m2s','m/s'];
  if(!weatherVars.every((v,i)=>columns?.includes(v+'[unit='+units[i]+']')))
   throw Error('Unexpected weather units');
  const data=parse(text,weatherVars),times=[...data.keys()].sort((a,b)=>a-b);
  const values=times.map(t=>{
   const [temp,rh,precip,wind]=data.get(t);
   return [temp===null||temp<=0?null:temp-273.15,
    rh===null||rh<-.05||rh>1.05?null:100*Math.min(1,Math.max(0,rh)),
    precip===null||precip<0?null:3600*precip,wind===null||wind<0?null:wind];
  });
  const start=Date.UTC(+run.slice(0,4),+run.slice(4,6)-1,+run.slice(6,8),+run.slice(8));
  return weatherSeries(times,values,start);
 });
}

async function extensionGrid(p,snapshot){
 const regional=snapshot?.m??{...await loadSnapshot('regional'),projection:{pole:26.7,centralLon:15}};
 const k=snapshot?.k??cell(regional,...rotatedPoint(regional,p));
 if(k<0)throw Error('Outside regional grid');
 const europe=await (snapshot?manifest('europe'):loadSnapshot('europe'));
 return {europe,center:geographicCell(regional,k)};
}

async function pointWeather(key,p,snapshot,pollenEnd){
 const base=snapshot?await weatherCell(snapshot.m,snapshot.k):await liveWeather(key,p,pollenEnd);
 if(!snapshot&&base.times.at(-1)!==pollenEnd)
  throw Error('Live pollen and weather horizons differ. Refresh to retry.');
 if(key==='europe')return base;
 try{
  const {europe,center}=await extensionGrid(p,snapshot);
  return await extendWeather(base,europe,center,
   i=>snapshot?weatherCell(europe,i):liveWeather('europe',geographicCell(europe,i),pollenEnd));
 }catch(e){return {...base,warning:'Regional hours only · '+e.message};}
}

function clearWeather(){
 $('fadeControl').hidden=true;
 $('fadeWeather').onchange=null;
 $('weatherChart').hidden=true;
 $('weatherInfo').textContent='';
}

async function showWeather(id,key,p,snapshot,pollenEnd){
 $('weatherInfo').textContent='Loading forecast…';
 try{
  const series=await pointWeather(key,p,snapshot,pollenEnd);
  if(id!==generation)return;
  const rows=await withHistory(series.times.map((t,i)=>[t,...series.values[i]]),'weather',key,p);
  if(id!==generation)return;
  const original=series.rawValues&&new Map(series.times.map((t,i)=>[t,series.rawValues[i]]));
  series.times=rows.map(row=>row[0]);
  series.values=rows.map(row=>row.slice(1));
  if(original)series.rawValues=series.times.map((t,i)=>original.get(t)??series.values[i]);
  const stamp=t=>new Date(t).toISOString().slice(0,16).replace('T',' ')+' UTC';
  let label=(snapshot?'Snapshot':'Live')+' · '+models[key].name+' run '+stamp(series.run);
  if(series.times[0]<series.run)label+=' · Archived forecasts from '+stamp(series.times[0]);
  if(series.transition)label+=' · Dashed line marks interpolated Europe from '+stamp(series.transition)+' (run '+stamp(series.europeRun)+')';
  if(series.warning)label+=' · '+series.warning;
  const toggle=$('fadeWeather');
  const fields=['temperature','humidity','precipitation','wind'].filter((_,i)=>series.offsets?.[i]!=null);
  $('fadeControl').hidden=!fields.length;
  function render(){
   const adjusted=fields.length&&toggle.checked;
   let note='';
   if(adjusted)note=' · Last-hour offsets for '+fields.join(', ')+' fade to zero over '+fadeHours+' hours. VPD is recalculated. Precipitation is unchanged.';
   else if(series.transition)note=' · Unadjusted European extension.';
   $('weatherInfo').textContent=label+note;
   return plotWeather(adjusted||!series.rawValues?series:{...series,values:series.rawValues});
  }
  if(fields.length)toggle.onchange=render;
  $('weatherChart').hidden=false;
  await render();
 }catch(e){
  if(id===generation){
   clearWeather();
   $('weatherInfo').textContent='Weather unavailable · '+e.message;
  }
 }
}

function plotWeather({times,values,transition}){
 const names=['Temperature (°C)','Relative humidity (%)','Vapour pressure deficit (kPa)','Precipitation intensity (mm/h)','Wind speed (m/s)'];
 const x=times.map(t=>new Date(t).toISOString()),rows=values.map(weatherValues);
 const layout={margin:{l:60,r:20,t:34,b:60},showlegend:false,annotations:[],shapes:[],
  hovermode:'x unified',grid:{rows:5,columns:1,pattern:'independent',ygap:.32}};
 const traces=names.map((name,i)=>{
  const suffix=i?String(i+1):'',xaxis='x'+suffix,yaxis='y'+suffix;
  layout['xaxis'+suffix]={type:'date',gridcolor:'#e4eaed',tickformat:'%d %b\n%H:%M',
   hoverformat:'%d %b %H:%M UTC',...(i===4?{title:{text:'Time (UTC)'}}:{matches:'x5',showticklabels:false})};
  layout['yaxis'+suffix]={gridcolor:'#e4eaed',fixedrange:true,rangemode:'tozero',
   ...(i===1?{range:[0,100]}:{}),zerolinecolor:'#79919c'};
  layout.annotations.push({text:name,x:0,y:1,xref:'paper',yref:yaxis+' domain',
   xanchor:'left',yanchor:'bottom',showarrow:false,font:{size:13}});
  if(transition){
   const boundary=new Date(transition).toISOString();
   layout.shapes.push({type:'line',xref:xaxis,yref:yaxis+' domain',x0:boundary,x1:boundary,
    y0:0,y1:1,line:{dash:'dash',color:'#87521a',width:1.5}});
  }
  return {name,x,y:rows.map(row=>row[i]),xaxis,yaxis,type:'scatter',mode:'lines',
   line:{color:['#a45a22','#226b8a','#357651','#3064aa','#69548e'][i],width:1.8},
   connectgaps:false,hovertemplate:'%{y:.'+[1,1,3,2,1][i]+'f}<extra></extra>'};
 });
 return Plotly.react('weatherChart',traces,layout,{responsive:true,displaylogo:false});
}
