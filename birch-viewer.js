'use strict';
// Share in-flight requests between point charts and projected Leaflet tiles.
const forecastCache=new Map();
function clearForecastCache(){forecastCache.clear();}
function cached(key,load){
 const hit=forecastCache.get(key);
 if(hit){forecastCache.delete(key);forecastCache.set(key,hit);return hit;}
 const pending=load().catch(error=>{
  if(forecastCache.get(key)===pending)forecastCache.delete(key);
  throw error;
 });
 forecastCache.set(key,pending);
 if(forecastCache.size>200)forecastCache.delete(forecastCache.keys().next().value);
 return pending;
}
function manifest(key){
 const url='./forecast/'+key+'/manifest.json';
 return cached(url,async()=>{
  const response=await fetch(url,{cache:'no-cache'});
  if(!response.ok)throw Error('Snapshot unavailable (HTTP '+response.status+')');
  const m=await response.json();
  if(key==='birch'||key==='hazel'){
   if(m.species!==key||m.variable!=='cumprob'||!m.days?.length)throw Error('Invalid onset forecast');
  }else{
   const [pole,lon,nx,ny]=key==='regional'?[26.7,15,750,800]:[30,0,549,459];
   if(m.format!=='silam-f32-gzip-v2'||m.region!==key||!m.times.length||!(m.block_hours>0)||
      m.nx!==nx||m.ny!==ny||Math.abs(m.projection.pole-pole)>1e-5||Math.abs(m.projection.centralLon-lon)>1e-5||
      m.variables.join(',')!=='cnc_,heatsum_,poll_left_')throw Error('Invalid hourly snapshot');
  }
  return m;
 });
}
function binaryGrid(url,length,options){
 return cached(url,async()=>{
  const response=await fetch(url,options);
  if(!response.ok)throw Error('Grid unavailable (HTTP '+response.status+')');
  let buffer=await response.arrayBuffer();
  const bytes=new Uint8Array(buffer);
  if(bytes[0]===31&&bytes[1]===139)
   buffer=await new Response(new Blob([buffer]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
  if(buffer.byteLength!==length)throw Error('Invalid grid length');
  return new DataView(buffer);
 });
}
function floats(url,count){return binaryGrid(url,count*4);}
function cell(m,x,y){
 const col=Math.round((x-m.x0)/m.dx),row=Math.round((y-m.y0)/m.dy);
 return col<0||col>=m.nx||row<0||row>=m.ny?-1:row*m.nx+col;
}
function tileKey(m,k){
 const t=m.tile_size;
 return Math.floor(k/m.nx/t)+'_'+Math.floor(k%m.nx/t);
}
async function hourlyTile(m,taxon,key,index){
 const [ty,tx]=key.split('_').map(Number),t=m.tile_size;
 const w=Math.min(t,m.nx-tx*t),h=Math.min(t,m.ny-ty*t);
 const start=index-index%m.block_hours,n=Math.min(m.block_hours,m.times.length-start);
 const url='./forecast/'+m.region+'/'+taxon+'/'+key+'_'+start+'.bin.gz?v='+encodeURIComponent(m.generated);
 const grid=await floats(url,3*n*w*h);
 return (k,i,v)=>{
  const offset=(v*n+i-start)*w*h+Math.floor(k/m.nx)%t*w+(k%m.nx)%t;
  const value=grid.getFloat32(offset*4,true);
  return Number.isFinite(value)?value:null;
 };
}
function rotatedPoint(m,p){
 const rad=Math.PI/180,a=(p.lng-m.projection.centralLon)*rad,b=p.lat*rad;
 const sp=Math.sin(m.projection.pole*rad),cp=Math.cos(m.projection.pole*rad);
 return [Math.atan2(Math.cos(b)*Math.sin(a),cp*Math.sin(b)+sp*Math.cos(b)*Math.cos(a))/rad,
  Math.asin(Math.max(-1,Math.min(1,sp*Math.sin(b)-cp*Math.cos(b)*Math.cos(a))))/rad];
}
async function staticRows(key,taxon,p,signal){
 const m=await manifest(key);
 signal.throwIfAborted();
 const k=cell(m,...rotatedPoint(m,p));
 if(k<0)throw Error('Point outside snapshot grid');
 const rows=await pollenCell(m,taxon,k);
 signal.throwIfAborted();
 return {rows,m,k,source:'Daily SILAM run · published '+m.generated.slice(0,16).replace('T',' ')+' UTC'};
}

async function pollenCell(m,taxon,k,start=0){
 const size=m.block_hours,first=Math.floor(start/size);
 const blocks=await Promise.all(Array.from({length:Math.ceil(m.times.length/size)-first},
  (_,i)=>hourlyTile(m,taxon,tileKey(m,k),(first+i)*size)));
 return m.times.slice(start).map((time,h)=>{
  const i=h+start,get=blocks[Math.floor(i/size)-first];
  return [Date.parse(time),...[0,1,2].map(v=>get(k,i,v))];
 });
}

async function livePollenCell(p,vars,signal){
 const concentration=query(vars.slice(0,1),12.5,p,'europe');
 const phenology=query(vars.slice(1),undefined,p,'europe');
 const [a,b]=await Promise.all([read(concentration,signal),read(phenology,signal)]);
 return merge(parse(a,vars.slice(0,1)),parse(b,vars.slice(1)));
}

function pollenFraction(value){
 return Number.isFinite(value)?Math.min(1,Math.max(0,value)):null;
}

// The regional state at the last shared hour is authoritative. Transfer European
// heat increments and proportional depletion, never a concentration offset.
function anchorPollen(last,anchor,row){
 const [time,concentration,heat,left]=row;
 const heatSum=[last[2],anchor[2],heat].every(Number.isFinite)
  ?Math.max(0,last[2]+(heat-anchor[2])):null;
 const local=pollenFraction(last[3]),initial=pollenFraction(anchor[3]),current=pollenFraction(left);
 let remaining=null;
 if(local!==null&&initial!==null&&current!==null){
  // When Europe has no stock, no depletion rate can be inferred.
  remaining=initial===0?local:local*Math.min(1,current/initial);
 }
 return [time,concentration,heatSum,remaining];
}

function joinPollen(rows,cells,grids){
 const last=rows.at(-1),start=grids[0].findIndex(row=>row[0]===last[0]);
 if(start<0||start+1>=grids[0].length)throw Error('Missing European overlap or extension');
 const sample=h=>{
  const time=last[0]+h*hourMs;
  const values=grids.map(g=>g[start+h]);
  if(values.some(row=>row?.[0]!==time))throw Error('European timestamps differ');
  return [time,...[1,2,3].map(v=>{
   let sum=0;
   for(let i=0;i<values.length;i++){
    const n=values[i][v];
    if(!Number.isFinite(n))return null;
    sum+=cells[i].weight*(v===3?pollenFraction(n):n);
   }
   return sum;
  })];
 };
 if(grids.some(g=>g.length!==grids[0].length))throw Error('European horizons differ');
 const anchor=sample(0);
 const extra=grids[0].slice(start+1).map((_,i)=>anchorPollen(last,anchor,sample(i+1)));
 return {rows:rows.concat(extra),transition:extra[0][0],held:pollenFraction(anchor[3])===0&&last[3]>0};
}

async function extendPollen(rows,p,taxon,vars,snapshot,signal){
 const {europe,center}=await extensionGrid(p,snapshot);
 const cells=neighbors(europe,center);
 signal.throwIfAborted();
 const start=snapshot?europe.times.findIndex(t=>Date.parse(t)===rows.at(-1)[0]):0;
 if(start<0)throw Error('Missing European anchor hour');
 const grids=await Promise.all(cells.map(({k})=>snapshot
  ?pollenCell(europe,taxon,k,start)
  :livePollenCell(geographicCell(europe,k),vars,signal)));
 signal.throwIfAborted();
 const result=joinPollen(rows,cells,grids);
 const model=snapshot?'run '+europe.times[0].slice(0,10):'live Best Time Series';
 const from=new Date(result.transition).toISOString().slice(0,16).replace('T',' ');
 result.note=' · Dashed line: Europe '+model+' from '+from+' UTC. Heat sum and pollen left anchored to Northern Europe.';
 if(result.held)result.note+=' No European pollen at handover, so the regional fraction is held constant.';
 return result;
}

function initLayers({map,rotate,domain,loadSnapshot,region,point}){
 const layer=$('layer'),time=$('layerTime'),info=$('layerInfo'),chart=$('onsetChart');
 const palette=[[36,65,123],[42,133,156],[108,182,117],[237,204,82],[192,89,37]];
 const missing=[116,113,128,255],absent=[0,0,0,0];
 let raster,revision=0,seriesRevision=0,pointRevision=0,selectedTime=null,current;
 function species(){return $('taxon').selectedOptions[0].text.toLowerCase();}
 function unsupported(){
  if(region()!=='regional')return 'P(onset) unavailable in Europe. Select Northern Europe.';
  if(species()==='alder')return 'P(onset) unavailable for Alder.';
  return '';
 }
 function sourceMask(s,taxon){
  const packed=atob(s.taxa[taxon].data);
  if(packed.length!==Math.ceil(s.nx*s.ny/4))throw Error('Invalid habitat mask');
  return k=>k<0?2:(packed.charCodeAt(k>>2)>>(2*(k&3)))&3;
 }
 async function onset(name,taxon){
  const [m,s]=await Promise.all([manifest(name),loadSnapshot('regional')]);
  for(const key of ['nx','ny','x0','y0','dx','dy']){
   const scale=key==='dx'?m.nx:key==='dy'?m.ny:1;
   if(!(Math.abs(s[key]-m[key])*scale<1e-5))throw Error('Onset grid and habitat mask differ');
  }
  return {m,mask:sourceMask(s,taxon)};
 }
 async function probability(m,d){
  if(d.state==='pre-risk'&&d.value===0)return ()=>0;
  if(!d.file)throw Error('Onset prediction unavailable for '+d.date);
  const grid=await floats('./forecast/'+m.species+'/'+d.file+'?v='+encodeURIComponent(m.generated),m.nx*m.ny);
  return k=>grid.getFloat32(k*4,true);
 }
 async function series(){
  const id=++seriesRevision,name=species(),taxon=$('taxon').value,msg=$('onsetInfo');
  $('onsetTitle').textContent=$('taxon').selectedOptions[0].text+' · cumulative P(onset)';
  Plotly.purge(chart);chart.hidden=true;
  msg.textContent=unsupported()||'Loading onset forecast…';
  if(unsupported())return;
  try{
   const {m,mask}=await onset(name,taxon);
   if(id!==seriesRevision)return;
   const k=cell(m,...rotate(point().lat,point().lng));
   if(mask(k)!==1){msg.textContent=mask(k)===0?'No inferred '+name+' source at this cell.':'Habitat data missing at this cell.';return;}
   const forecast=await Promise.all(m.days.map(async d=>{
    try{return (await probability(m,d))(k);}catch{return null;}
   }));
   if(id!==seriesRevision)return;
   const rows=await withHistory(m.days.map((d,i)=>[Date.parse(d.date),forecast[i]]),'onset','regional',point(),name);
   if(id!==seriesRevision)return;
   const x=rows.map(row=>new Date(row[0]).toISOString().slice(0,10)),y=rows.map(row=>row[1]);
   if(y.every(v=>v===null))throw Error('No daily predictions available');
   const notes=['Experimental M7 · archived and combined SILAM forecasts · UTC',
    name==='hazel'?'Geographically unvalidated · provisional days 1–100':'Validated in Sweden only · days 60–300'];
   if(m.days.some(d=>d.state==='pre-risk'))notes.push('Zero before the risk period');
   if(m.days.some(d=>d.state==='held'))notes.push('Final probability held after the risk period');
   if(y.includes(null))notes.push('Unavailable on '+x.filter((_,i)=>y[i]===null).join(', '));
   msg.textContent=notes.join(' · ');
   chart.hidden=false;
   Plotly.react(chart,[{x,y,type:'scatter',mode:'lines+markers',connectgaps:false,
    line:{color:'#286c83'},hovertemplate:'%{x}<br>%{y:.2%}<extra></extra>'}],
    {margin:{l:55,r:20,t:12,b:42},xaxis:{type:'date',dtick:Math.ceil(x.length/7)*utcDay,tickformat:'%d %b',title:'Date (UTC)'},
     yaxis:{range:[0,1],tickformat:'.0%',fixedrange:true},showlegend:false},{responsive:true,displaylogo:false});
  }catch(e){if(id===seriesRevision)msg.textContent='P(onset) unavailable. '+e.message;}
 }
 function color(v,min,max){
  const u=Math.max(0,Math.min(1,(v-min)/(max-min||1)))*4,i=Math.min(3,Math.floor(u)),f=u-i;
  return [...palette[i].map((c,k)=>Math.round(c+(palette[i+1][k]-c)*f)),255];
 }
 function paint(state,k,get){
  if(state.mask){
   const code=state.mask(k);
   if(code!==1)return code===0?absent:missing;
   if(state.kind==='habitat')return [0,131,82,255];
  }
  const v=get(k);
  return v===null?missing:color(v,state.min,state.max);
 }
 // Group pixels by native data tile. Only load blocks intersecting the viewport.
 function makeRaster(state){
  const {m,id}=state;
  const Grid=L.GridLayer.extend({createTile(coords,done){
   const canvas=document.createElement('canvas'),size=this.getTileSize().x;
   canvas.width=canvas.height=size;
   const ctx=canvas.getContext('2d'),image=ctx.createImageData(size,size);
   const origin=coords.scaleBy(this.getTileSize()).add([.5,.5]);
   const lons=Array.from({length:size},(_,i)=>map.unproject(origin.add([i,0]),coords.z).lng);
   const groups=new Map();
   for(let j=0;j<size;j++){
    const lat=map.unproject(origin.add([0,j]),coords.z).lat;
    for(let i=0;i<size;i++){
     const k=cell(m,...rotate(lat,lons[i]));
     if(k<0)continue;
     const key=state.hourly?tileKey(m,k):'';
     if(!groups.has(key))groups.set(key,[]);
     groups.get(key).push(k,4*(j*size+i));
    }
   }
   Promise.all([...groups].map(async([key,pixels])=>{
    let get;
    try{get=await state.load(key);}
    catch(e){if(id===revision)info.textContent=state.description+' · Some tiles unavailable';get=()=>null;}
    if(id!==revision)return;
    for(let i=0;i<pixels.length;i+=2)image.data.set(paint(state,pixels[i],get),pixels[i+1]);
   })).then(()=>{if(id===revision){ctx.putImageData(image,0,0);done(null,canvas);}});
   return canvas;
  }});
  return new Grid({pane:'pollenPresencePane',opacity:.65,noWrap:true,bounds:domain.getBounds().pad(.01)});
 }
 async function readout(){
  const state=current,id=++pointRevision,el=$('mapValue');
  el.textContent='';
  if(!state)return;
  const {m,mask}=state,k=cell(m,...rotate(point().lat,point().lng));
  let label='Missing';
  if(k>=0){
   if(mask&&mask(k)!==1)label=mask(k)===0?'No inferred source':'Missing habitat data';
   else if(state.kind==='habitat')label='Inferred source';
   else try{
    const v=(await state.load(tileKey(m,k)))(k);
    if(v!==null)label=state.format(v);
   }catch{label='Unavailable';}
  }
  if(id===pointRevision&&state===current)el.textContent='Selected cell · '+label;
 }
 function clear(){
  ++revision;raster?.remove();current=null;
  $('mapValue').textContent='';$('legend').textContent='';$('scale').hidden=true;
  $('timeControl').hidden=true;time.replaceChildren();
 }
 function choose(times){
  const target=selectedTime??Date.parse(times[0]);
  const index=times.reduce((best,t,i)=>Math.abs(Date.parse(t)-target)<Math.abs(Date.parse(times[best])-target)?i:best,0);
  time.replaceChildren(...times.map(t=>new Option(t.slice(0,16).replace('T',' '),t)));
  time.selectedIndex=index;selectedTime=Date.parse(times[index]);$('timeControl').hidden=false;
  return index;
 }
 async function show(){
  clear();
  const id=revision,kind=layer.value,key=region(),taxon=$('taxon').value,name=species();
  const state={kind,id,min:0,max:1,load:()=>null};
  info.textContent='Loading layer…';
  try{
   if(kind==='habitat'){
    const s=await loadSnapshot(key);
    if(id!==revision)return;
    state.m=s;state.mask=sourceMask(s,taxon);
    state.description='Static SILAM habitat mask · '+s.timestamp;
    $('legend').textContent='Green · inferred source   /   Clear · no inferred source   /   Grey · missing';
   }else if(kind==='onset'){
    if(unsupported()){info.textContent=unsupported();return;}
    const {m,mask}=await onset(name,taxon);
    if(id!==revision)return;
    const d=m.days[choose(m.days.map(d=>d.date))];
    const get=await probability(m,d);
    if(id!==revision)return;
    Object.assign(state,{m,mask,load:()=>get,format:v=>(100*v).toFixed(2)+'%',
     description:'Daily M7 snapshot · '+d.date+' UTC'+(d.state==='held'?' · Held at '+d.target:'')});
   }else{
    const m=await manifest(key);
    if(id!==revision)return;
    const index=choose(m.times),v=kind==='heat'?1:2,field=m.variables[v]+'POLLEN_'+taxon;
    const unit=m.units[field],percent=v===2&&unit==='1';
    if(v===1)[state.min,state.max]=m.ranges[field];
    Object.assign(state,{m,hourly:true,description:'Daily SILAM snapshot · '+time.selectedOptions[0].text+' UTC',
     format:z=>percent?(z*100).toFixed(2)+'%':Number(z.toPrecision(6))+' '+unit,
     load:async key=>{const get=await hourlyTile(m,taxon,key,index);return k=>get(k,index,v);}});
   }
   if(kind!=='habitat'){
    $('legend').textContent=state.format(state.min)+' — '+state.format(state.max)+' · Grey = missing'+(state.mask?' · Clear = no inferred source':'');
    $('scale').hidden=state.min===state.max;
   }
   current=state;info.textContent=state.description;
   raster=makeRaster(state).addTo(map);readout();
  }catch(e){if(id===revision)info.textContent='Layer unavailable. '+e.message;}
 }
 layer.addEventListener('change',show);
 time.addEventListener('change',()=>{selectedTime=Date.parse(time.value);show();});
 return {show,clear,series,readout};
}
