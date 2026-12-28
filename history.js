'use strict';
const utcDay=86400000;
function historyStart(weeks=Number($('historyWeeks').value),now=Date.now()){
 return Math.floor(now/utcDay)*utcDay-weeks*7*utcDay;
}

async function archiveIndex(){
 return cached('history/index.json',async()=>{
  const response=await fetch('./history/index.json',{cache:'no-cache',signal:AbortSignal.timeout(10000)});
  if(!response.ok)throw Error('History unavailable');
  return response.json();
 });
}

// Daily tiles contain the first 24 forecast hours, or one daily onset value.
// Fetch a single spatial tile per date. Missing dates are never extrapolated.
async function archiveDay(key,day,kind,grid,k,taxon){
 const side=32,x=k%grid.nx,y=Math.floor(k/grid.nx);
 const i=Math.floor(x/side),j=Math.floor(y/side);
 const width=Math.min(side,grid.nx-i*side),height=Math.min(side,grid.ny-j*side);
 const area=width*height,offset=y%side*width+x%side;
 const planes={weather:96,pollen:216,onset:2}[kind],bytes=kind==='weather'?2:4;
 const url='./history/'+key+'/'+day+'/'+kind+'/'+j+'_'+i+'.gz';
 const data=await binaryGrid(url,planes*area*bytes,{signal:AbortSignal.timeout(15000)});
 function value(plane){
  const pos=(plane*area+offset)*bytes;
  if(kind==='weather'){
   const raw=data.getInt16(pos,true);
   return raw===-32768?null:raw*[.1,.1,.01,.1][Math.floor(plane/24)];
  }
  const n=data.getFloat32(pos,true);
  return Number.isFinite(n)?n:null;
 }
 const time=Date.parse(day);
 if(kind==='onset')return [[time,value(taxon==='birch'?0:1)]];
 const pollen=['ALDER_m22','BIRCH_m22','HAZEL_m23'].indexOf(taxon);
 return Array.from({length:24},(_,h)=>{
  const fields=kind==='weather'?[0,1,2,3]:[3*pollen,3*pollen+1,3*pollen+2];
  return [time+(h+1)*hourMs,...fields.map(f=>value(f*24+h))];
 });
}

function combineHistory(rows,past,start,step){
 const current=rows.filter(row=>row[0]>=start);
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
 const start=historyStart(),step=kind==='onset'?utcDay:hourMs;
 const previous=[];
 if(rows[0][0]>start+step){
  try{
   const {grid,days}=(await archiveIndex())[key];
   const k=cell(grid,...rotatedPoint(grid,p));
   if(k<0)throw Error('Outside historical grid');
   const dates=Object.keys(days).filter(day=>days[day][kind]&&Date.parse(day)>=start&&
    Date.parse(day)+(kind==='onset'?0:hourMs)<rows[0][0]).sort();
   const blocks=await Promise.all(dates.map(day=>archiveDay(key,day,kind,grid,k,taxon).catch(()=>[])));
   previous.push(...blocks.flat());
  }catch{ /* Current forecast remains usable if the optional archive is unavailable. */ }
 }
 const first=previous.findIndex(row=>row.slice(1).some(Number.isFinite));
 return combineHistory(rows,first<0?[]:previous.slice(first),start,step);
}
