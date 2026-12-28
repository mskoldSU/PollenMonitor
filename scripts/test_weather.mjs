import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const buffer=new DataView(new ArrayBuffer(16));
[200,-32768,500,700,360,0,45,11].forEach((v,i)=>buffer.setInt16(i*2,v,true));
const context=vm.createContext({binaryGrid:async(_,n)=>{assert.equal(n,16);return buffer;}});
vm.runInContext(readFileSync('weather.js','utf8'),context);
const h=3600000;
const m={nx:17,ny:1,region:'regional',times:[1,2].map(i=>new Date(i*h).toISOString()),
 weather:{format:'i16le-gzip-v1',tile_size:16,run:new Date(0).toISOString(),missing:-32768,
 fields:['temp_2m','relat_humid_2m','prec_rate','windspeed_10m'].map((name,i)=>({
  name,offset:0,scale:[.1,.1,.01,.1][i]}))}};
const base=await context.weatherCell(m,16);
assert.deepEqual([...base.values[0]],[20,50,3.6,4.5]);
assert.equal(base.values[1][0],null);
assert.equal(context.weatherValues(base.values[1])[2],null);
assert.ok(Math.abs(context.weatherValues(base.values[0])[2]-1.16914)<.00001);
context.rotatedPoint=(_,p)=>p;
const grid={nx:2,ny:2,x0:0,y0:0,dx:1,dy:1};
const load=k=>context.weatherSeries([2*h,3*h,4*h],[[0],[k,k===1?null:90,1,1],[k,40,2,2]],h);
const merged=await context.extendWeather(base,grid,[.25,.75],load);
assert.deepEqual([...merged.times],[h,2*h,3*h,4*h]);
assert.equal(merged.transition,3*h);
assert.equal(merged.europeRun,h);
assert.deepEqual([...merged.values[2]],[1.75,null,1,1]);
assert.equal(context.weatherValues(merged.values[2])[2],null);
await assert.rejects(context.extendWeather(base,grid,[-.1,0],load),/Outside/);
await assert.rejects(context.extendWeather(base,grid,[0,0],()=>context.weatherSeries([4*h],[[0]],3*h)),/contiguous/);
assert.throws(()=>context.weatherSeries([h,h],[],0),/timestamps/);

// Use the same CSV parser as the pollen viewer, including NCSS quoted units.
const html=readFileSync('index.html','utf8');
vm.runInContext(html.slice(html.indexOf('function csvRows('),html.indexOf('function merge(')),context);
context.AbortSignal=AbortSignal;
context.cached=(_,load)=>load();
context.query=(vars,height)=>{
 assert.equal(height,undefined);
 assert.equal(vars.length,4);
 return 'live';
};
context.read=async()=>({run:'2026122800',text:
 'time,prec_rate[unit="kg/m2s"],temp_2m[unit="K"],windspeed_10m[unit="m/s"],relat_humid_2m[unit="frac."]\n'+
 '2026-12-28T02:00:00Z,-9.99999e14,,2,1.001\n'+
 '2026-12-28T01:00:00Z,0.001,293.15,4.5,0.5\n'});
const end=Date.parse('2026-12-28T02:00:00Z');
const live=await context.pointWeather('europe',{},null,end);
assert.deepEqual([...live.values[0]],[20,50,3.6,4.5]);
assert.deepEqual([...live.values[1]],[null,100,null,2]);
await assert.rejects(context.pointWeather('europe',{},null,end+h),/horizons differ/);
