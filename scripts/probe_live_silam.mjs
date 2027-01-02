const proxy='https://silam-proxy.skoldmobile.workers.dev/';
const point={latitude:'59.33000',longitude:'18.07000'};
const pollen='BIRCH_m22';
const groups=[
 ['concentration',['cnc_POLLEN_'+pollen],{vertCoord:'12.5'}],
 ['phenology',['heatsum_POLLEN_'+pollen,'poll_left_POLLEN_'+pollen],{}],
 ['weather',['temp_2m','relat_humid_2m','prec_rate','windspeed_10m'],{}],
];

const models={regional:'silam_regional_pollen_v6_1',europe:'silam_europe_pollen_v6_1'};
async function probe(source,region,name,vars,extra){
 const base=source==='proxy'?proxy:'https://thredds.silam.fmi.fi/thredds/ncss/grid/'+
  models[region]+'/'+models[region]+'_best.ncd';
 const url=new URL(base);
 for(const [key,value] of Object.entries({var:vars.join(','),...point,time:'all',timeStride:'1',accept:'csv',...extra,
    ...((source==='proxy')?{region}:{})}))
  url.searchParams.set(key,value);
 const details={source,region,query:name,request_url:url.href};
 const start=performance.now();
 const response=await fetch(url,{signal:AbortSignal.timeout(60000),cache:'no-store'});
 const elapsed=Math.round(performance.now()-start);
 const run=response.headers.get('X-SILAM-Run'),reportedRegion=response.headers.get('X-SILAM-Region');
 if(!response.ok)return {...details,status:response.status,run,reported_region:reportedRegion,
  elapsed_ms:elapsed,error_body:(await response.text()).slice(0,240)};
 const lines=(await response.text()).trim().split(/\r?\n/);
 if(lines.length<2)return {...details,status:response.status,run,reported_region:reportedRegion,
  elapsed_ms:elapsed,error:'empty CSV response'};
 const header=lines[0].replace(/^\uFEFF/,'').split(',').map(value=>value.replaceAll('"',''));
 const timeIndex=header.findIndex(value=>/^time(?:\[|$)/i.test(value));
 if(timeIndex<0)return {...details,status:response.status,run,reported_region:reportedRegion,
  elapsed_ms:elapsed,error:'no time column',header};
 const values=vars.map(variable=>{
  const index=header.findIndex(value=>value.startsWith(variable+'[')||value===variable);
  if(index<0)return {variable,error:'missing column'};
  return {variable,unit:header[index].match(/\[unit=([^\]]+)\]/)?.[1]||null};
 });
 if(values.some(value=>value.error))return {...details,status:response.status,run,
  reported_region:reportedRegion,elapsed_ms:elapsed,error:'missing requested CSV column',header,units:values};
 const times=lines.slice(1).map(line=>Date.parse(line.split(',')[timeIndex]?.replaceAll('"','')))
  .filter(Number.isFinite);
 if(!times.length)return {...details,status:response.status,run,reported_region:reportedRegion,
  elapsed_ms:elapsed,error:'no parseable timestamps',header,units:values};
 const unique=[...new Set(times)].sort((a,b)=>a-b);
 return {...details,status:response.status,run,reported_region:reportedRegion,elapsed_ms:elapsed,
  rows:times.length,unique_timestamps:unique.length,
  first_utc:new Date(unique[0]).toISOString(),last_utc:new Date(unique.at(-1)).toISOString(),
  units:values,duplicate_timestamps:times.length!==unique.length,missing_units:values.some(value=>!value.unit)};
}

const results=[];
for(const region of ['regional','europe'])
 for(const [name,vars,extra] of groups){
  try{results.push(await probe('proxy',region,name,vars,extra));}
  catch(error){results.push({source:'proxy',region,query:name,error:String(error.message||error)});}
 }
for(const region of ['regional','europe']){
 const [name,vars,extra]=groups[2];
 try{results.push(await probe('upstream',region,name,vars,extra));}
 catch(error){results.push({source:'upstream',region,query:name,error:String(error.message||error)});}
}
const report={checked_at:new Date().toISOString(),point,results};
console.log(JSON.stringify(report,null,2));
if(process.env.GITHUB_STEP_SUMMARY)
 await (await import('node:fs/promises')).appendFile(process.env.GITHUB_STEP_SUMMARY,
  '\n### Live SILAM NCSS probe\n\n```json\n'+JSON.stringify(report,null,2)+'\n```\n');
if(results.some(result=>result.error||result.source==='proxy'&&!result.run))process.exitCode=1;
