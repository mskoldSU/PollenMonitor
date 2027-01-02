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

// Last common hour is +2 here. The European grid has an x/y gradient.
const local=context.weatherSeries([h,2*h],[[50,50,0,9],[10,95,3,1]],0);
const forecast=k=>context.weatherSeries(
 Array.from({length:14},(_,i)=>(i+2)*h),
 Array.from({length:14},(_,i)=>i===0?[k,80,5,4]:[i===3?null:2*k,90,0,2]),h);
const faded=await context.extendWeather(local,grid,[.25,.75],forecast);
assert.deepEqual([...faded.offsets],[8.25,15,null,-3]);
assert.deepEqual([...faded.values[1]],[10,95,3,1]);
assert.deepEqual([...faded.rawValues[2]],[3.5,90,0,2]);
assert.deepEqual([...faded.values[2]],[3.5+8.25*11/12,100,0,0]);
assert.equal(context.weatherValues(faded.values[2])[2],0);
assert.equal(faded.values[4][0],null);
assert.deepEqual([...faded.values[7]],[7.625,97.5,0,.5]);
for(let i=13;i<=14;i++)assert.deepEqual(faded.values[i],faded.rawValues[i]);
const noOverlap=await context.extendWeather(local,grid,[0,0],()=>context.weatherSeries([3*h],[[1,2,3,4]],2*h));
assert.deepEqual(noOverlap.values,noOverlap.rawValues);

// Pollen uses the last matching hour, interpolating before computing depletion.
const pollen=vm.createContext({});
for(const file of ['birch-viewer.js','weather.js'])vm.runInContext(readFileSync(file,'utf8'),pollen);
const regional=[[h,2,20,.75],[2*h,3,23,.5]];
const corners=[{weight:.25},{weight:.75}];
const european=[
 [[h,10,0,1],[2*h,11,1,.25],[3*h,12,2,.25],[4*h,0,3,-1e-8]],
 [[h,1,0,1],[2*h,3,5,.75],[3*h,4,8,.25],[4*h,0,9,0]]
];
const joint=pollen.joinPollen(regional,corners,european);
assert.equal(joint.transition,3*h);
assert.deepEqual(joint.rows.slice(0,2),regional);
assert.deepEqual([...joint.rows[2]],[3*h,6,25.5,.2]);
assert.deepEqual([...joint.rows[3]],[4*h,0,26.5,0]);
const anchored=(local,initial,left)=>pollen.anchorPollen([0,1,2,local],[0,2,3,initial],[h,3,4,left])[3];
assert.equal(anchored(0,.1,.05),0);
assert.equal(anchored(.6,0,0),.6);
assert.equal(anchored(.6,.2,.3),.6);
assert.equal(anchored(.6,.9,null),null);
assert.equal(anchored(.6,null,.5),null);
assert.throws(()=>pollen.joinPollen(regional,corners,european.map(g=>g.slice(2))),/overlap/);
assert.throws(()=>pollen.joinPollen(regional,corners,european.map(g=>g.filter(r=>r[0]!==3*h))),/timestamps/);

// UTC week windows cross calendar years. Live data wins at the join.
vm.runInContext(readFileSync('history.js','utf8'),pollen);
for(const weeks of [0,1,2,3,4]){
 assert.equal(pollen.historyStart(weeks,Date.parse('2027-01-03T23:59:00Z')),
  Date.parse('2027-01-03')-weeks*7*24*h);
}
const history=pollen.combineHistory([[4*h,0],[5*h,1]],[[h,10],[2*h,5],[4*h,100]],2*h,h);
assert.deepEqual(history.map(r=>r.join()).join('|'),'7200000,5|10800000,|14400000,0|18000000,1');
assert.equal(pollen.combineHistory([[4*h,1]],[],h,h)[0][0],4*h);
assert.equal(pollen.combineHistory([[h,10],[2*h,20]],[],2*h,h).length,1);

// Shading is per variable. Zero is data, and an isolated null breaks the line.
const iso=i=>new Date(i*h).toISOString();
const bands=pollen.missingBands({x:[1,2,3,4].map(iso),y:[0,null,2,0],xaxis:'x2',yaxis:'y2'},[iso(0),iso(5)],h);
assert.deepEqual(Array.from(bands,b=>[Date.parse(b.x0)/h,Date.parse(b.x1)/h]),[[0,1],[1,3],[4,5]]);
assert.ok(bands.every(b=>b.layer==='below'&&b.xref==='x2'&&b.yref==='y2 domain'));
assert.equal(pollen.missingBands({x:[0,1].map(iso),y:[0,0]},[iso(0),iso(1)],h).length,0);

// Independent model traces: union coverage and full Europe horizon.
const dual=[
 {x:[1,2].map(iso),y:[0,1],xaxis:'x',yaxis:'y'},
 {x:[1,2,3,4].map(iso),y:[null,2,3,4],xaxis:'x',yaxis:'y'}
];
assert.equal(pollen.traceEnd(dual),4*h);
assert.deepEqual(Array.from(pollen.timelineShapes(dual,[],[iso(0),iso(4)],h),b=>[Date.parse(b.x0)/h,Date.parse(b.x1)/h]),[[0,1]]);
let plotted;
pollen.$=()=>null;
pollen.renderTimeline=(_,traces,layout)=>{plotted={traces,layout};};
pollen.status=()=>{};
const begin=html.indexOf('function pointPollenAxis('),stop=html.indexOf('const proxy=',begin);
vm.runInContext(html.slice(begin,stop),pollen);
pollen.plot([[h,0,20,.5],[2*h,1,21,.4]],'test',[[h,100,10,.9],[3*h,144,12,.8]],'Northern Europe');
assert.equal(plotted.traces.length,6);
assert.equal(plotted.traces[0].line.dash,'solid');
assert.equal(plotted.traces[3].line.dash,'dash');
assert.equal(plotted.traces[3].y[1],12);
assert.equal(plotted.traces[4].y[0],10);
assert.ok(plotted.layout.yaxis.range[1]>=12);
pollen.plotWeather({times:[h],values:[[5,80,0,2]],modelName:'Northern Europe',comparison:{times:[h,2*h],values:[[8,90,1,3],[9,92,2,4]]}});
assert.equal(plotted.traces.length,10);
assert.equal(plotted.traces[0].y[0],5);
assert.equal(plotted.traces[5].y[0],8);
assert.equal(plotted.traces[5].line.dash,'dash');

// The map point axis is bounded in concentration units, not transformed units.
assert.equal(pollen.pointPollenAxis([0,1e-9]).range[1],Math.sqrt(10));
assert.equal(pollen.pointPollenAxis([20000]).range[1],Math.sqrt(15000));
assert.ok(pollen.pointPollenAxis([20000]).ticktext.includes('15,000'));
pollen.plot([[h,20000,1,.5]],'test',[[h,40000,2,.4]],'Northern Europe');
assert.equal(plotted.layout.yaxis.range[1],Math.sqrt(15000));
assert.equal(plotted.traces[3].customdata[0],40000);
assert.equal(plotted.traces[3].y[0],200);
