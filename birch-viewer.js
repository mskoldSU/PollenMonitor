/* Birch phenology: daily native-grid raster and selected-point forecast. */
window.initBirchViewer=function({map,region,point,rotate,domain,refreshBase,disablePresence}){
 const $=id=>document.getElementById(id);
 const toggle=$('birchToggle'),controls=$('birchControls'),date=$('birchDate'),info=$('birchInfo'),panel=$('birchPanel');
 let manifest=null,loading=null,buffers=new Map(),values=null,revision=0,pointRevision=0;
 const root='./forecast/birch/';
 const palette=[[36,65,123],[42,133,156],[108,182,117],[237,204,82],[192,89,37]];
 function color(value,max){
  const u=Math.max(0,Math.min(1,value/max))*4,i=Math.min(3,Math.floor(u)),f=u-i;
  return palette[i].map((v,k)=>Math.round(v+(palette[i+1][k]-v)*f));
 }
 function maxValue(){return manifest.variable==='cumprob'?1:Math.max(1,...manifest.days.map(d=>d.max));}
 function label(){return manifest.variable==='cumprob'?'P(birch onset)':'Winter chilling (days)';}
 function unit(v){return manifest.variable==='cumprob'?(100*v).toFixed(1)+'%':v.toFixed(0)+' days';}
 async function meta(){
  if(manifest)return manifest;
  if(!loading)loading=(async()=>{
   const r=await fetch(root+'manifest.json',{cache:'no-cache'});
   if(!r.ok)throw Error('Birch data unavailable (HTTP '+r.status+')');
   const m=await r.json();
   if(m.format!=='birch-grid-f32-gzip-v1'||m.nx!==750||m.ny!==800||!m.days.length||
      !['chill_days','cumprob'].includes(m.variable)||m.projection.pole!==26.7||m.projection.centralLon!==15)throw Error('Unexpected birch manifest');
   manifest=m;
   date.replaceChildren(...m.days.map((d,i)=>new Option(d.date,String(i))));
   date.selectedIndex=0;
   $('birchTitle').textContent=label();
   return m;
  })().finally(()=>{loading=null;});
  return loading;
 }
 async function load(i){
  const m=await meta(),d=m.days[i],key=m.generated+'/'+d.file;
  if(!buffers.has(key)){
   const promise=(async()=>{
    const r=await fetch(root+d.file+'?v='+encodeURIComponent(m.generated));
    if(!r.ok)throw Error('Birch grid HTTP '+r.status);
    let b=await r.arrayBuffer();
    const u=new Uint8Array(b);
    if(u[0]===31&&u[1]===139)b=await new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
    if(b.byteLength!==4*m.nx*m.ny)throw Error('Invalid birch grid size');
    return new DataView(b);
   })().catch(e=>{buffers.delete(key);throw e;});
   buffers.set(key,promise);
  }
  return buffers.get(key);
 }
 function cell(p){
  const [x,y]=rotate(p.lat,p.lng),m=manifest;
  const col=Math.round((x-m.x0)/m.dx),row=Math.round((y-m.y0)/m.dy);
  return col<0||col>=m.nx||row<0||row>=m.ny?-1:row*m.nx+col;
 }
 map.createPane('birchPane');const pane=map.getPane('birchPane');pane.style.zIndex=350;pane.style.pointerEvents='none';
 const Raster=L.GridLayer.extend({createTile(coords){
  const t=document.createElement('canvas'),s=this.getTileSize().x;t.width=t.height=s;
  const ctx=t.getContext('2d'),im=ctx.createImageData(s,s),origin=coords.scaleBy(this.getTileSize()).add([.5,.5]);
  if(!values||!manifest)return t;
  const max=maxValue(),lons=Array.from({length:s},(_,i)=>map.unproject(origin.add([i,0]),coords.z).lng);
  for(let j=0;j<s;j++){
   const lat=map.unproject(origin.add([0,j]),coords.z).lat;
   for(let i=0;i<s;i++){
    const k=cell({lat,lng:lons[i]});if(k<0)continue;
    const v=values.getFloat32(k*4,true);if(!Number.isFinite(v))continue;
    const c=color(v,max),p=4*(j*s+i);im.data[p]=c[0];im.data[p+1]=c[1];im.data[p+2]=c[2];im.data[p+3]=255;
   }
  }
  ctx.putImageData(im,0,0);return t;
 }});
 const raster=new Raster({pane:'birchPane',opacity:.65,noWrap:true});
 async function show(){
  const id=++revision;raster.remove();values=null;
  controls.hidden=!toggle.checked||region()!=='regional';panel.hidden=controls.hidden;
  if(controls.hidden){refreshBase();return;}
  refreshBase();info.textContent='Loading birch phenology…';
  try{
   const m=await meta();if(id!==revision)return;
   const i=Number(date.value)||0,grid=await load(i);if(id!==revision)return;
   values=grid;raster.options.bounds=domain().pad(.01);raster.addTo(map);
   const max=maxValue();
   $('birchScale').style.background='linear-gradient(to right,'+palette.map(c=>'rgb('+c.join(',')+')').join(',')+')';
   $('birchScaleMin').textContent=unit(0);$('birchScaleMax').textContent=unit(max);
   info.textContent=label()+' · '+m.days[i].date+' UTC · Experimental; geographic validation Sweden only.';
   updatePoint();
  }catch(e){if(id===revision){info.textContent=e.message;Plotly.purge('birchChart');}}
 }
 async function updatePoint(){
  const id=++pointRevision;
  if(!toggle.checked||region()!=='regional')return;
  try{
   const m=await meta(),p=point(),k=cell(p);
   if(k<0)throw Error('Selected point outside birch grid');
   const grids=await Promise.all(m.days.map((_,i)=>load(i)));
   if(id!==pointRevision||!toggle.checked||region()!=='regional')return;
   const ys=grids.map(g=>g.getFloat32(k*4,true)),prob=m.variable==='cumprob';
   Plotly.react('birchChart',[{x:m.days.map(d=>d.date),y:ys,type:'scatter',mode:'lines+markers',line:{color:'#286c83'},hovertemplate:'%{x}<br>%{y:'+ (prob?'.1%':'.0f')+'}<extra></extra>'}],
    {margin:{l:65,r:15,t:15,b:45},xaxis:{type:'date',title:'Date (UTC)',tickformat:'%d %b'},yaxis:{title:label(),...(prob?{range:[0,1],tickformat:'.0%'}:{rangemode:'tozero'})},shapes:[{type:'line',xref:'x',yref:'paper',x0:m.days[Number(date.value)||0].date,x1:m.days[Number(date.value)||0].date,y0:0,y1:1,line:{dash:'dot',color:'#777'}}],showlegend:false},{responsive:true,displaylogo:false});
  }catch(e){if(id===pointRevision)info.textContent=e.message;}
 }
 toggle.addEventListener('change',()=>{if(toggle.checked)disablePresence();show();});
 date.addEventListener('change',show);
 return {updatePoint,regionChanged(){toggle.disabled=region()!=='regional';if(toggle.disabled)toggle.checked=false;show();},hide(){if(toggle.checked){toggle.checked=false;show();}},refresh(){manifest=null;buffers.clear();if(toggle.checked)show();}};
};
