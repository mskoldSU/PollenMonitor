/* Regional phenology: daily native-grid raster and selected-point forecast. */
window.initPhenologyViewer=function(species,{map,region,point,rotate,domain,refreshBase,disablePresence}){
 const hazel=species==='hazel',title=hazel?'Hazel':'Birch';
 const $=suffix=>document.getElementById(species+suffix);
 const toggle=$('Toggle'),controls=$('Controls'),date=$('Date'),info=$('Info'),panel=$('Panel');
 let manifest=null,loading=null,buffers=new Map(),values=null,revision=0,pointRevision=0;
 let mask=null,maskLoading=null;
 const root='./forecast/'+species+'/';
 const palette=[[36,65,123],[42,133,156],[108,182,117],[237,204,82],[192,89,37]];
 function color(value,max){
  const u=Math.max(0,Math.min(1,value/max))*4,i=Math.min(3,Math.floor(u)),f=u-i;
  return palette[i].map((v,k)=>Math.round(v+(palette[i+1][k]-v)*f));
 }
 function maxValue(){return manifest.variable==='cumprob'?1:Math.max(1,...manifest.days.map(d=>d.max));}
 function label(){return manifest.variable==='cumprob'?'P('+species+' onset by date)':'Winter chilling (days)';}
 function unit(v){return manifest.variable==='cumprob'?(100*v).toFixed(1)+'%':v.toFixed(0)+' days';}
 async function meta(){
  if(manifest)return manifest;
  if(!loading)loading=(async()=>{
   const r=await fetch(root+'manifest.json',{cache:'no-cache'});
   if(!r.ok)throw Error(hazel?'Hazel forecast unavailable. The provisional season covers days 1–100 only.':'Birch data unavailable (HTTP '+r.status+')');
   const m=await r.json();
   if(m.format!==species+'-grid-f32-gzip-v1'||m.nx!==750||m.ny!==800||!m.days.length||
      !(hazel?['cumprob']:['chill_days','cumprob']).includes(m.variable)||m.projection.pole!==26.7||m.projection.centralLon!==15)throw Error('Unexpected '+species+' manifest');
   manifest=m;
   date.replaceChildren(...m.days.map((d,i)=>new Option(d.date,String(i))));
   date.selectedIndex=0;
   $('Title').textContent=label();
   return m;
  })().finally(()=>{loading=null;});
  return loading;
 }
 async function load(i){
  const m=await meta(),d=m.days[i],key=m.generated+'/'+d.file;
  if(!buffers.has(key)){
   const promise=(async()=>{
    const r=await fetch(root+d.file+'?v='+encodeURIComponent(m.generated));
    if(!r.ok)throw Error(title+' grid HTTP '+r.status);
    let b=await r.arrayBuffer();
    const u=new Uint8Array(b);
    if(u[0]===31&&u[1]===139)b=await new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
    if(b.byteLength!==4*m.nx*m.ny)throw Error('Invalid '+species+' grid size');
    return new DataView(b);
   })().catch(e=>{buffers.delete(key);throw e;});
   buffers.set(key,promise);
  }
  return buffers.get(key);
 }
 async function loadMask(m){
  if(!maskLoading&&!mask)maskLoading=(async()=>{
   const r=await fetch('./source-mask.json',{cache:'no-cache'});
   if(!r.ok)throw Error(title+' presence mask HTTP '+r.status);
   const s=await r.json();
   if(s.nx!==750||s.ny!==800||!s.dataset?.includes('/silam_regional_pollen_v6_1/')||
      s.encoding!=='2-bit little-endian, row-major y,x; 0=zero, 1=positive, 2=missing')throw Error('Unexpected '+species+' presence mask');
   const packed=atob(s.taxa[hazel?'HAZEL_m23':'BIRCH_m22'].data);
   if(packed.length!==Math.ceil(s.nx*s.ny/4))throw Error('Invalid '+species+' presence mask size');
   return {s,packed};
  })().then(v=>{mask=v;return v;}).finally(()=>{maskLoading=null;});
  const v=mask||await maskLoading,s=v.s;
  if(s.nx!==m.nx||s.ny!==m.ny||
     Math.abs(s.x0-m.x0)>1e-5||Math.abs(s.y0-m.y0)>1e-5||
     Math.abs(s.dx-m.dx)*m.nx>1e-5||Math.abs(s.dy-m.dy)*m.ny>1e-5)throw Error(title+' presence mask grid mismatch');
  return v;
 }
 function present(k){
  return !!mask&&k>=0&&((mask.packed.charCodeAt(k>>2)>>(2*(k&3)))&3)===1;
 }
 function cell(p){
  const [x,y]=rotate(p.lat,p.lng),m=manifest;
  const col=Math.round((x-m.x0)/m.dx),row=Math.round((y-m.y0)/m.dy);
  return col<0||col>=m.nx||row<0||row>=m.ny?-1:row*m.nx+col;
 }
 map.createPane(species+'Pane');const pane=map.getPane(species+'Pane');pane.style.zIndex=350;pane.style.pointerEvents='none';
 const Raster=L.GridLayer.extend({createTile(coords){
  const t=document.createElement('canvas'),s=this.getTileSize().x;t.width=t.height=s;
  const ctx=t.getContext('2d'),im=ctx.createImageData(s,s),origin=coords.scaleBy(this.getTileSize()).add([.5,.5]);
  if(!values||!manifest||!mask)return t;
  const max=maxValue(),lons=Array.from({length:s},(_,i)=>map.unproject(origin.add([i,0]),coords.z).lng);
  for(let j=0;j<s;j++){
   const lat=map.unproject(origin.add([0,j]),coords.z).lat;
   for(let i=0;i<s;i++){
    const k=cell({lat,lng:lons[i]});if(!present(k))continue;
    const v=values.getFloat32(k*4,true);if(!Number.isFinite(v))continue;
    const c=color(v,max),p=4*(j*s+i);im.data[p]=c[0];im.data[p+1]=c[1];im.data[p+2]=c[2];im.data[p+3]=255;
   }
  }
  ctx.putImageData(im,0,0);return t;
 }});
 const raster=new Raster({pane:species+'Pane',opacity:.65,noWrap:true});
 async function show(){
  const id=++revision;++pointRevision;raster.remove();values=null;
  controls.hidden=!toggle.checked||region()!=='regional';panel.hidden=controls.hidden;
  if(controls.hidden){refreshBase();return;}
  refreshBase();info.textContent='Loading '+species+' phenology…';
  try{
   const m=await meta();if(id!==revision)return;
   const i=Number(date.value)||0,[grid]=await Promise.all([load(i),loadMask(m)]);if(id!==revision)return;
   values=grid;raster.options.bounds=domain().pad(.01);raster.addTo(map);
   const max=maxValue();
   $('Scale').style.background='linear-gradient(to right,'+palette.map(c=>'rgb('+c.join(',')+')').join(',')+')';
   $('ScaleMin').textContent=unit(0);$('ScaleMax').textContent=unit(max);
   const source=m.first_forecast_date>m.days[0].date.slice(0,4)+'-01-01'
    ? 'Daily SILAM forecast archives from Jan 1, then combined regional and European forecasts from '+m.first_forecast_date+'.'
    : 'Combined regional and European SILAM forecasts from Jan 1.';
   info.textContent=hazel
    ? label()+' · '+m.days[i].date+' UTC · Inferred hazel sources only. Experimental and geographically unvalidated. Provisional days 1–100. '+source
    : label()+' · '+m.days[i].date+' UTC · Inferred '+species+'-source presence only · Experimental; geographic validation Sweden only.';
   updatePoint();
  }catch(e){if(id===revision){info.textContent=e.message;Plotly.purge(species+'Chart');}}
 }
 async function updatePoint(){
  const id=++pointRevision;
  if(!toggle.checked||region()!=='regional')return;
  try{
   const m=await meta(),p=point(),k=cell(p);
   if(k<0)throw Error('Selected point outside '+species+' grid');
   await loadMask(m);
   if(id!==pointRevision||!toggle.checked||region()!=='regional')return;
   if(!present(k)){
    Plotly.purge(species+'Chart');
    $('Chart').textContent='No inferred '+species+' source at the selected grid cell.';
    return;
   }
   const grids=await Promise.all(m.days.map((_,i)=>load(i)));
   if(id!==pointRevision||!toggle.checked||region()!=='regional')return;
   const ys=grids.map(g=>g.getFloat32(k*4,true)),prob=m.variable==='cumprob';
   if(!$('Chart')._fullLayout)$('Chart').textContent='';
   Plotly.react(species+'Chart',[{x:m.days.map(d=>d.date),y:ys,type:'scatter',mode:'lines+markers',line:{color:'#286c83'},hovertemplate:'%{x}<br>%{y:'+ (prob?'.1%':'.0f')+'}<extra></extra>'}],
    {margin:{l:65,r:15,t:15,b:45},xaxis:{type:'date',title:'Date (UTC)',tickformat:'%d %b',dtick:86400000},yaxis:{title:label(),...(prob?{range:[0,1],tickformat:'.0%'}:{rangemode:'tozero'})},shapes:[{type:'line',xref:'x',yref:'paper',x0:m.days[Number(date.value)||0].date,x1:m.days[Number(date.value)||0].date,y0:0,y1:1,line:{dash:'dot',color:'#777'}}],showlegend:false},{responsive:true,displaylogo:false});
  }catch(e){if(id===pointRevision)info.textContent=e.message;}
 }
 toggle.addEventListener('change',()=>{if(toggle.checked)disablePresence();show();});
 date.addEventListener('change',show);
 return {updatePoint,regionChanged(){toggle.disabled=region()!=='regional';if(toggle.disabled)toggle.checked=false;show();},hide(){if(toggle.checked){toggle.checked=false;show();}},refresh(){manifest=null;buffers.clear();if(toggle.checked)show();}};
};
