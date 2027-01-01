#!/usr/bin/env node
// Measure the proposed gzip + typed-array decode path in headless Chromium.
import {readFile, writeFile} from 'node:fs/promises';
import {resolve, join} from 'node:path';

const root=resolve(process.argv[2] ?? '');
const output=resolve(process.argv[3] ?? join(root,'browser-decode.json'));
if(!process.argv[2]) throw Error('Usage: node scripts/benchmark_silam_decode.mjs FIXTURE_DIRECTORY [REPORT.json]');
const modulePath=process.env.PLAYWRIGHT_MODULE ?? 'playwright';
const {chromium}=await import(modulePath);
const manifest=JSON.parse(await readFile(join(root,'manifest.json'),'utf8'));
const browser=await chromium.launch({headless:true});
try {
  const page=await browser.newPage();
  const decoded=await page.evaluate(async fixtures=>{
    const decode=(raw,fixture)=>{
      const view=new DataView(raw), results=[];
      let offset=0;
      for(const field of fixture.fields){
        const count=field.shape.reduce((a,b)=>a*b,1), values=new Float32Array(count);
        const codec=field.codec, scale=field.heat_scale;
        for(let i=0;i<count;i++){
          let value;
          if(codec==='float32'||codec==='float32-2sig'){
            value=view.getFloat32(offset,true); offset+=4;
          }else if(codec==='log16'){
            const code=view.getUint16(offset,true); offset+=2;
            value=code===65535?NaN:code===0?0:code<=1000?code*0.0001:0.1*Math.exp((code-1000)*Math.log1p(0.02));
          }else if(codec==='heat16'){
            const code=view.getUint16(offset,true); offset+=2;
            value=code===65535?NaN:code/scale;
          }else if(codec==='left8'){
            const code=view.getUint8(offset); offset++;
            value=code===255?NaN:code/254;
          }else if(codec==='left16'){
            const code=view.getUint16(offset,true); offset+=2;
            value=code===65535?NaN:code/65534;
          }else throw Error('Unsupported codec '+codec);
          values[i]=value;
        }
        results.push(values);
      }
      if(offset!==raw.byteLength) throw Error(`Decoded ${offset} of ${raw.byteLength} bytes`);
      return results;
    };
    const rows=[];
    for(const fixture of fixtures){
      const binary=Uint8Array.from(atob(fixture.base64),c=>c.charCodeAt(0));
      const timed=[]; let wireBytes=0,expandedBytes=0,decodedValues=0;
      for(let repeat=0;repeat<12;repeat++){
        const start=performance.now();
        const stream=new Blob([binary]).stream().pipeThrough(new DecompressionStream('gzip'));
        const raw=await new Response(stream).arrayBuffer();
        const values=decode(raw,fixture);
        const elapsed=performance.now()-start;
        if(repeat>1) timed.push(elapsed);
        wireBytes=binary.byteLength; expandedBytes=raw.byteLength;
        decodedValues=values.reduce((sum,value)=>sum+value.length,0);
      }
      timed.sort((a,b)=>a-b);
      rows.push({region:fixture.region,layout:fixture.layout,variant:fixture.variant,
        tile_bytes:wireBytes,expanded_wire_bytes:expandedBytes,decoded_float32_values:decodedValues,
        p50_ms:timed[Math.floor(timed.length*0.5)],p95_ms:timed[Math.floor(timed.length*0.95)]});
    }
    return rows;
  },await Promise.all(manifest.fixtures.map(async fixture=>({...fixture,
    base64:(await readFile(join(root,fixture.file),'base64'))}))));
  const report={browser:'Chromium',repetitions:12,warmups:2,fixtures:decoded};
  await writeFile(output,JSON.stringify(report,null,2)+'\n');
  console.log(JSON.stringify(report,null,2));
}finally{await browser.close();}
