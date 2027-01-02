'use strict';
const weatherVars=['temp_2m','relat_humid_2m','prec_rate','windspeed_10m'];
const hourMs=3600000;

function weatherValues([t,rh,precip,wind]){
 const vpd=t===null||rh===null?null:0.6108*Math.exp(17.27*t/(t+237.3))*(1-rh/100);
 return [t,rh,vpd,precip,wind];
}

function weatherSeries(times,values,run){
 if(!times.length||times.length!==values.length||times.some((t,i)=>
    !Number.isFinite(t)||t%hourMs!==0||(i>0&&t<=times[i-1])))
  throw Error('Invalid hourly SILAM timestamps');
 const expandedTimes=[],expandedValues=[];
 for(let i=0;i<times.length;i++){
  if(i)for(let missing=times[i-1]+hourMs;missing<times[i];missing+=hourMs){
   expandedTimes.push(missing);expandedValues.push([null,null,null,null]);
  }
  expandedTimes.push(times[i]);expandedValues.push(values[i]);
 }
 return {times:expandedTimes,values:expandedValues,run};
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

function liveWeather(key,p){
 const url=query(weatherVars,undefined,p,key);
 return cached(url,async()=>{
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

async function pointWeather(key,p){
 const base=await liveWeather(key,p);
 if(key==='europe')return base;
 try{
  const comparison=await liveWeather('europe',p);
  return {...base,comparison};
 }catch(e){return {...base,warning:'Europe unavailable · '+e.message};}
}

function clearWeather(){
 $('weatherChart').hidden=true;
 $('weatherInfo').textContent='';
}

async function showWeather(id,key,p){
 $('weatherInfo').textContent='Loading forecast…';
 try{
  const series=await pointWeather(key,p);
  if(id!==generation)return;
  const stamp=t=>new Date(t).toISOString().slice(0,16).replace('T',' ')+' UTC';
  const base=series,comparison=series.comparison;
  let label='Live SILAM Best Time Series · '+models[key].name+' · latest catalog run '+stamp(base.run);
  label+=' · available '+stamp(base.times[0])+' to '+stamp(base.times.at(-1));
  if(comparison)label+=' · Europe run '+stamp(comparison.run)+' · Solid: Northern Europe; dashed: Europe';
  if(series.warning)label+=' · '+series.warning;
  $('weatherInfo').textContent=label;
  $('weatherChart').hidden=false;
  await plotWeather({...base,comparison,modelName:key==='regional'?'Northern Europe':'Europe'});
 }catch(e){
  if(id===generation){
   clearWeather();
   $('weatherInfo').textContent='Weather unavailable · '+e.message;
  }
 }
}

function plotWeather({times,values,comparison,modelName}){
 const names=['Temperature (°C)','Relative humidity (%)','Vapour pressure deficit (kPa)','Precipitation intensity (mm/h)','Wind speed (m/s)'];
 const layout={margin:{l:60,r:20,t:comparison?54:34,b:60},showlegend:!!comparison,legend:{orientation:'h',x:0,y:1.09,groupclick:'togglegroup'},annotations:[],shapes:[],
  hovermode:'x unified',grid:{rows:5,columns:1,pattern:'independent',ygap:.32}};
 const datasets=[{times,values,name:modelName||'Selected model',dash:'solid'},...(comparison?[{...comparison,name:'Europe',dash:'dash'}]:[])];
 for(let i=0;i<names.length;i++){
  const suffix=i?String(i+1):'',yaxis='y'+suffix;
  layout['xaxis'+suffix]={type:'date',gridcolor:'#e4eaed',tickformat:'%d %b\n%H:%M',
   hoverformat:'%d %b %H:%M UTC',...(i===4?{title:{text:'Time (UTC)'}}:{matches:'x5',showticklabels:false})};
  layout['yaxis'+suffix]={gridcolor:'#e4eaed',fixedrange:true,rangemode:'tozero',
   ...(i===1?{range:[0,100]}:{}),zerolinecolor:'#79919c'};
  layout.annotations.push({text:names[i],x:0,y:1,xref:'paper',yref:yaxis+' domain',
   xanchor:'left',yanchor:'bottom',showarrow:false,font:{size:13}});
 }
 const traces=datasets.flatMap(({times,values,name,dash})=>{
  const x=times.map(t=>new Date(t).toISOString()),rows=values.map(weatherValues);
  return names.map((_,i)=>{
   const suffix=i?String(i+1):'';
   return {name,x,y:rows.map(row=>row[i]),xaxis:'x'+suffix,yaxis:'y'+suffix,type:'scatter',mode:'lines',
    line:{color:['#a45a22','#226b8a','#357651','#3064aa','#69548e'][i],width:1.8,dash},
    legendgroup:name,showlegend:i===0,connectgaps:false,hovertemplate:'%{y:.'+[1,1,3,2,1][i]+'f}<extra>%{fullData.name}</extra>'};
  });
 });
 return renderTimeline($('weatherChart'),traces,layout);
}
