const proxy='https://silam-proxy.skoldmobile.workers.dev/';
const point={latitude:'59.33000',longitude:'18.07000'};
const pollen='BIRCH_m22';
const groups=[
 ['concentration',['cnc_POLLEN_'+pollen],{vertCoord:'12.5'}],
 ['phenology',['heatsum_POLLEN_'+pollen,'poll_left_POLLEN_'+pollen],{}],
 ['weather',['temp_2m','relat_humid_2m','prec_rate','windspeed_10m'],{}],
];

async function probe(region,name,vars,extra){
 const url=new URL(proxy);
 for(const [key,value] of Object.entries({region,...point,var:vars.join(','),...extra}))
  url.searchParams.set(key,value);
 const start=performance.now();
 const response=await fetch(url,{signal:AbortSignal.timeout(60000),cache:'no-store'});
 const elapsed=Math.round(performance.now()-start);
 if(!response.ok)throw Error(`${region} ${name}: HTTP ${response.status} ${(await response.text()).slice(0,160)}`);
 const lines=(await response.text()).trim().split(/\r?\n/);
 if(lines.length<2)throw Error(`${region} ${name}: empty CSV response`);
 const header=lines[0].replace(/^\uFEFF/,'').split(',').map(value=>value.replaceAll('"',''));
 const timeIndex=header.findIndex(value=>/^time(?:\[|$)/i.test(value));
 if(timeIndex<0)throw Error(`${region} ${name}: no time column`);
 const values=vars.map(variable=>{
  const index=header.findIndex(value=>value.startsWith(variable+'[')||value===variable);
  if(index<0)throw Error(`${region} ${name}: missing ${variable} column`);
  return {variable,unit:header[index].match(/\[unit=([^\]]+)\]/)?.[1]||null};
 });
 const times=lines.slice(1).map(line=>Date.parse(line.split(',')[timeIndex]?.replaceAll('"','')))
  .filter(Number.isFinite);
 if(!times.length)throw Error(`${region} ${name}: no parseable timestamps`);
 const unique=[...new Set(times)].sort((a,b)=>a-b);
 if(times.length!==unique.length)throw Error(`${region} ${name}: duplicate timestamps`);
 if(values.some(value=>!value.unit))throw Error(`${region} ${name}: one or more units are missing`);
 return {region,query:name,run:response.headers.get('X-SILAM-Run'),elapsed_ms:elapsed,
  rows:times.length,unique_timestamps:unique.length,
  first_utc:new Date(unique[0]).toISOString(),last_utc:new Date(unique.at(-1)).toISOString(),
  units:values,duplicate_timestamps:times.length!==unique.length};
}

const results=[];
for(const region of ['regional','europe'])
 for(const [name,vars,extra] of groups){
  try{results.push(await probe(region,name,vars,extra));}
  catch(error){results.push({region,query:name,error:String(error.message||error)});}
 }
const report={checked_at:new Date().toISOString(),point,results};
console.log(JSON.stringify(report,null,2));
if(process.env.GITHUB_STEP_SUMMARY)
 await (await import('node:fs/promises')).appendFile(process.env.GITHUB_STEP_SUMMARY,
  '\n### Live SILAM NCSS probe\n\n```json\n'+JSON.stringify(report,null,2)+'\n```\n');
if(results.some(result=>result.error||!result.run))process.exitCode=1;
