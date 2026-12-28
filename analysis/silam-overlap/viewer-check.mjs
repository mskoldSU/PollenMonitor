// Run at repository root with SITE pointing at the unmodified snapshot build.
import fs from 'node:fs';
import vm from 'node:vm';
import zlib from 'node:zlib';
const site=process.env.SITE;
const ctx=vm.createContext({});
for(const file of ['birch-viewer.js','weather.js'])vm.runInContext(fs.readFileSync(file,'utf8'),ctx);
ctx.manifest=region=>JSON.parse(fs.readFileSync(site+'/forecast/'+region+'/manifest.json'));
ctx.binaryGrid=async url=>{
 const buf=zlib.gunzipSync(fs.readFileSync(site+'/'+url));
 return new DataView(buf.buffer,buf.byteOffset,buf.byteLength);
};
const p={lat:61.895,lng:13.663},m=ctx.manifest('regional'),eu=ctx.manifest('europe');
const k=ctx.cell(m,...ctx.rotatedPoint(m,p)),center=ctx.geographicCell(m,k);
const series=await ctx.pointWeather('regional',p,{m,k});
const corners=ctx.neighbors(eu,center);
const data=await Promise.all(corners.map(c=>ctx.weatherCell(eu,c.k)));
const interpolated=eu.times.map((_,h)=>ctx.weatherValues([0,1,2,3].map(v=>
 corners.reduce((s,c,i)=>s+c.weight*data[i].values[h][v],0))));
console.log(JSON.stringify({k,center,corners,transition:series.transition,times:series.times,
 displayed:series.values.map(ctx.weatherValues),interpolated}));
