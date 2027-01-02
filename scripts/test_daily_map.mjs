import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const context=vm.createContext({});
vm.runInContext(readFileSync('birch-viewer.js','utf8'),context);
context.floats=async(url,count)=>{
 assert.match(url,/days\/2027-01-02\/BIRCH_m22\/0_0\.bin\.gz/);
 assert.equal(count,6);
 const data=new DataView(new ArrayBuffer(count*4));
 [0,2,4,10,12,14].forEach((value,i)=>data.setFloat32(i*4,value,true));
 data.setFloat32(4*4,Number.NaN,true);
 return data;
};
const m={region:'regional',nx:2,ny:1,tile_size:32,generated:'x'};
const get=await context.dailyTile(m,'BIRCH_m22','0_0','2027-01-02');
assert.equal(get(0,0),0); // exact zero is data
assert.equal(get(1,0),2);
assert.equal(get(1,1),10);
assert.equal(get(0,2),null); // NaN means missing
assert.equal(get(1,2),14);
const dates=context.dailyMapDays(
 [{date:'2027-01-08',index:0},{date:'2027-01-09',index:1}],
 ['2027-01-01','2027-01-08']);
assert.deepEqual(JSON.parse(JSON.stringify(dates)),[
 {date:'2027-01-01',history:true},{date:'2027-01-08',index:0},{date:'2027-01-09',index:1}
]);
console.log('Daily SILAM Float32 decoding, zero handling, and forecast/history date joins passed.');
