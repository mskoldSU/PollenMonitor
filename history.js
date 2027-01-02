'use strict';
const utcDay=86400000;

async function archiveIndex(){
 return cached('history/index.json',async()=>{
  const response=await fetch('./history/index.json',{cache:'no-cache',signal:AbortSignal.timeout(10000)});
  if(!response.ok)throw Error('History unavailable');
  return response.json();
 });
}

async function mapHistoryDays(region,kind='pollen'){
 const index=await archiveIndex();
 return Object.entries(index[region]?.days||{}).filter(([,meta])=>meta?.[kind])
  .map(([date,meta])=>({date,history:true,model_run_utc:meta.model_run_utc,ranges:meta.ranges})).sort((a,b)=>a.date.localeCompare(b.date));
}

async function historicalOnsetTile(region,day,taxon,tile,grid){
 const [ty,tx]=tile.split('_').map(Number),side=32;
 const width=Math.min(side,grid.nx-tx*side),height=Math.min(side,grid.ny-ty*side);
 const area=width*height,index=taxon==='birch'?0:taxon==='hazel'?1:-1;
 if(index<0)throw Error('Historical M7 map unavailable for this taxon');
 const data=await binaryGrid('./history/'+region+'/'+day+'/onset/'+tile+'.gz',2*area*4);
 return k=>{
  const local=(Math.floor(k/grid.nx)%side)*width+(k%grid.nx)%side;
  const number=data.getFloat32((index*area+local)*4,true);
  return Number.isFinite(number)?number:null;
 };
}

async function historicalPollenTile(region,day,taxon,tile,grid){
 const [ty,tx]=tile.split('_').map(Number),side=32;
 const width=Math.min(side,grid.nx-tx*side),height=Math.min(side,grid.ny-ty*side);
 const area=width*height,index=['ALDER_m22','BIRCH_m22','HAZEL_m23'].indexOf(taxon);
 if(index<0)throw Error('Unknown pollen taxon');
 const data=await binaryGrid('./history/'+region+'/'+day+'/pollen/'+tile+'.gz',9*area*4);
 return k=>{
  const local=(Math.floor(k/grid.nx)%side)*width+(k%grid.nx)%side;
  return value=>{
   const number=data.getFloat32((3*index+value)*area*4+local*4,true);
   return Number.isFinite(number)?number:null;
  };
 };
}

// Onset history remains a daily M7 output. SILAM pollen history is map-only.
async function archiveDay(key,day,kind,grid,k,taxon){
 if(kind!=='onset')throw Error('Hourly SILAM history is no longer published');
 const side=32,x=k%grid.nx,y=Math.floor(k/grid.nx);
 const i=Math.floor(x/side),j=Math.floor(y/side);
 const width=Math.min(side,grid.nx-i*side),height=Math.min(side,grid.ny-j*side);
 const area=width*height,offset=y%side*width+x%side;
 const planes=2,bytes=4;
 const url='./history/'+key+'/'+day+'/'+kind+'/'+j+'_'+i+'.gz';
 const data=await binaryGrid(url,planes*area*bytes,{signal:AbortSignal.timeout(15000)});
 function value(plane){
  const pos=(plane*area+offset)*bytes;
  const n=data.getFloat32(pos,true);
  return Number.isFinite(n)?n:null;
 }
 const time=Date.parse(day);
 return [[time,value(taxon==='birch'?0:1)]];
}

function combineHistory(rows,past,step){
 const current=rows;
 if(!current.length)return rows;
 const prior=past.filter(row=>row[0]>=start&&row[0]<current[0][0]);
 const result=[];
 for(const row of prior.concat(current)){
  if(result.length&&row[0]-result.at(-1)[0]>step){
   result.push([result.at(-1)[0]+step,...row.slice(1).map(()=>null)]);
  }
  result.push(row);
 }
 return result;
}

async function withHistory(rows,kind,key,p,taxon){
 const step=utcDay;
 const previous=[];
 if(rows.length){
  try{
   const {grid,days}=(await archiveIndex())[key];
   const k=cell(grid,...rotatedPoint(grid,p));
   if(k<0)throw Error('Outside historical grid');
   const dates=Object.keys(days).filter(day=>days[day][kind]&&Date.parse(day)<rows[0][0]).sort();
   const blocks=await Promise.all(dates.map(day=>archiveDay(key,day,kind,grid,k,taxon).catch(()=>[])));
   previous.push(...blocks.flat());
  }catch{ /* Current forecast remains usable if the optional archive is unavailable. */ }
 }
 const first=previous.findIndex(row=>row.slice(1).some(Number.isFinite));
 return combineHistory(rows,first<0?[]:previous.slice(first),step);
}

// Plotly matches subplots within a figure. Keep the three separate figures on
// the same UTC window as well, even when their data arrive in a different order.
let timelineZoom=null;
let timelineRevision=0;
const syncingTimeline=new WeakSet();

function timelinePanels(){
 return ['chart','onsetChart','weatherChart'].map($).filter(el=>!el.hidden&&(el.timelineTraces||el.data)?.length);
}

function finiteExtent(traces){
 let min=Infinity,max=-Infinity;
 for(const trace of traces){
  const count=Math.min(trace.x?.length||0,trace.y?.length||0);
  for(let i=0;i<count;i++){
   const time=Date.parse(trace.x[i]),value=trace.y[i];
   if(Number.isFinite(time)&&Number.isFinite(value)){min=Math.min(min,time);max=Math.max(max,time);}
  }
 }
 return min===Infinity?null:[min,max];
}

function resetTimeline(){
 timelineZoom=null;timelineRevision++;
 for(const el of ['chart','onsetChart','weatherChart'].map($)){
  if(!el)continue;
  el.timelineKind=null;el.timelineTraces=null;el.timelineBounds=null;
 }
}

function timelineRange(incoming=null){
 const panels=timelinePanels().map(el=>({kind:el.timelineKind,traces:el.timelineTraces||el.data}));
 if(incoming)panels.push(incoming);
 const hourly=panels.filter(panel=>panel.kind==='hourly').map(panel=>finiteExtent(panel.traces)).filter(Boolean);
 const source=hourly.length?hourly:panels.filter(panel=>panel.kind==='onset').map(panel=>finiteExtent(panel.traces)).filter(Boolean);
 if(!source.length)return null;
 const start=Math.min(...source.map(range=>range[0]));
 const end=Math.max(...source.map(range=>range[1]));
 return [new Date(start).toISOString(),new Date(end===start?end+(hourly.length?hourMs:utcDay):end).toISOString()];
}

function missingBands(trace,range,step){
 const start=Date.parse(range[0]),end=Date.parse(range[1]),bands=[];
 let previous=null;
 function shade(a,b){
  if(b<=a)return;
  bands.push({type:'rect',layer:'below',xref:trace.xaxis||'x',yref:(trace.yaxis||'y')+' domain',
   x0:new Date(a).toISOString(),x1:new Date(b).toISOString(),y0:0,y1:1,
   fillcolor:'#e4e8eb',line:{width:0}});
 }
 for(let i=0;i<trace.x.length;i++){
  if(!Number.isFinite(trace.y[i]))continue;
  const time=Date.parse(trace.x[i]);
  if(previous===null)shade(start,time);
  else if(time-previous>step)shade(previous,time);
  previous=time;
 }
 shade(previous??start,end);
 return bands;
}

function timelineShapes(traces,lines,range,step){
 if(!range)return lines;
 // Shade only periods where neither model has data on the same panel.
 const panels=new Map();
 for(const trace of traces){
  const key=(trace.xaxis||'x')+':'+(trace.yaxis||'y');
  if(!panels.has(key))panels.set(key,{xaxis:trace.xaxis,yaxis:trace.yaxis,points:new Map()});
  const points=panels.get(key).points;
  trace.x.forEach((time,i)=>{if(Number.isFinite(trace.y[i]))points.set(Date.parse(time),1);});
 }
 const bands=[...panels.values()].flatMap(({xaxis,yaxis,points})=>{
  const times=[...points.keys()].sort((a,b)=>a-b);
  return missingBands({x:times.map(t=>new Date(t).toISOString()),y:times.map(()=>1),xaxis,yaxis},range,step);
 });
 return [...lines,...bands];
}

function setTimelineRange(el,range,full){
 const changes={};
 for(const key of Object.keys(el.layout).filter(k=>/^xaxis\d*$/.test(k))){
  changes[key+'.range']=range.slice();
  changes[key+'.autorange']=false;
 }
 if(full){
  const lines=el.layout.shapes?.filter(s=>s.type==='line')||[];
  changes.shapes=timelineShapes(el.timelineTraces||el.data,lines,full,el.timelineKind==='onset'?utcDay:hourMs);
 }
 syncingTimeline.add(el);
 return Plotly.relayout(el,changes).finally(()=>syncingTimeline.delete(el));
}

function syncTimeline(event){
 if(syncingTimeline.has(this))return;
 const keys=Object.keys(event).filter(k=>/^xaxis\d*\.(range|autorange)/.test(k));
 if(!keys.length)return;
 const reset=keys.some(k=>k.endsWith('autorange')&&event[k]);
 timelineZoom=reset?null:this._fullLayout.xaxis.range.slice();
 const range=timelineZoom||timelineRange();
 if(!range)return;
 for(const el of timelinePanels()){
  if(el!==this||reset)setTimelineRange(el,range);
 }
}

async function renderTimeline(el,traces,layout,kind='hourly'){
 const revision=timelineRevision;
 el.timelineKind=kind;el.timelineTraces=traces;
 const full=timelineRange({kind,traces}),range=timelineZoom||full;
 Object.assign(layout.margin,{l:65,r:25,autoexpand:false});
 for(const key of Object.keys(layout).filter(k=>/^xaxis\d*$/.test(k))){
  Object.assign(layout[key],{tickformat:'%d %b\n%H:%M',gridcolor:'#e4eaed'});
  if(range)Object.assign(layout[key],{range:range.slice(),autorange:false});
 }
 layout.shapes=timelineShapes(traces,layout.shapes||[],full,kind==='onset'?utcDay:hourMs);
 const pending=Plotly.react(el,traces,layout,{responsive:true,displaylogo:false});
 el.timelineHandler??=syncTimeline.bind(el);
 el.removeListener('plotly_relayout',el.timelineHandler);
 el.on('plotly_relayout',el.timelineHandler);
 await pending;
 if(revision!==timelineRevision||el.timelineTraces!==traces)return;
 const latest=timelineRange(),latestRange=timelineZoom||latest;
 if(!latest)return;
 await Promise.all(timelinePanels().map(panel=>{
  panel.timelineBounds=latest.join();
  return setTimelineRange(panel,latestRange,latest);
 }));
}
