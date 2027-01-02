import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const calls=[];
const source=readFileSync('cloudflare-worker.js','utf8').replace('export default {','globalThis.worker = {');
const context=vm.createContext({URL,Response,Set,Number,Object,RegExp,fetch:async input=>{
 const url=String(input);calls.push(url);
 if(url.includes('/thredds/catalog/'))return new Response(
  '<dataset name="SILAM-POLLEN-regional_v6_1_2027010200.nc4"/>',{status:200});
 return new Response('time,temp_2m[unit="K"]\n2027-01-02T01:00:00Z,280\n',{status:200});
}});
vm.runInContext(source,context);
const query=new URL('https://worker.example/?region=regional&latitude=59.33000&longitude=18.07000&var=windspeed_10m%2Ctemp_2m%2Cprec_rate%2Crelat_humid_2m&time=all&timeStride=1&accept=csv');
const response=await context.worker.fetch(new Request(query));
assert.equal(response.status,200);
assert.equal(response.headers.get('X-SILAM-Run'),'2027010200');
assert.equal(response.headers.get('Access-Control-Expose-Headers'),'X-SILAM-Region, X-SILAM-Run');
const forwarded=new URL(calls.at(-1));
assert.equal(forwarded.searchParams.get('var'),'windspeed_10m,temp_2m,prec_rate,relat_humid_2m');
assert.equal(forwarded.searchParams.get('time'),'all');

const bad=new URL('https://worker.example/?region=regional&latitude=59&longitude=18&var=temp_2m%2Cunknown%2Cprec_rate%2Cwindspeed_10m');
const rejected=await context.worker.fetch(new Request(bad));
assert.equal(rejected.status,400);
assert.equal(await rejected.text(),'Invalid query');
console.log('Worker weather validation is order independent and retains its variable allowlist.');
