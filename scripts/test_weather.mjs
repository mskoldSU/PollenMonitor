import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const html=readFileSync('index.html','utf8');
const context=vm.createContext({});
context.AbortSignal=AbortSignal;
vm.runInContext(html.slice(html.indexOf('function csvRows('),html.indexOf('function merge(')),context);
context.cached=(_,load)=>load();
context.query=(vars,_height,_point,key)=>key;
context.read=async key=>{
 if(key==='europe')throw Error('Europe unavailable');
 return {run:'2027010200',text:
  'time,temp_2m[unit="K"],relat_humid_2m[unit="frac."],prec_rate[unit="kg/m2s"],windspeed_10m[unit="m/s"]\n'+
  '2027-01-02T01:00:00Z,293.15,0.5,0.001,4.5\n'+
  '2027-01-02T02:00:00Z,,1.001,-9.99999e14,2\n'};
};
vm.runInContext(readFileSync('weather.js','utf8'),context);
const h=3600000;
const live=await context.pointWeather('regional',{});
assert.deepEqual([...live.values[0]],[20,50,3.6,4.5]);
assert.deepEqual([...live.values[1]],[null,100,null,2]);
assert.match(live.warning,/Europe unavailable/);
assert.equal(context.weatherValues(live.values[1])[2],null);
const gap=context.weatherSeries([h,3*h],[[1,2,3,4],[5,6,7,8]],0);
assert.deepEqual([...gap.times],[h,2*h,3*h]);
assert.deepEqual([...gap.values[1]],[null,null,null,null]);

// Forecast hours remain raw and the model series can have different ends.
const local=context.weatherSeries([h,2*h],[[5,40,0,3],[6,50,1,4]],0);
const european=context.weatherSeries([h,2*h,3*h],[[8,80,2,7],[9,90,3,8],[10,95,4,9]],0);
assert.equal(local.times.at(-1),2*h);
assert.equal(european.times.at(-1),3*h);
assert.equal(local.values[1][0],6);
console.log('Live weather stays model-native, hourly, and independently available.');
