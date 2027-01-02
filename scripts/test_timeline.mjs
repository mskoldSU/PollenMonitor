import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const hour=3600000,day=24*hour,base=Date.parse('2027-01-01T00:00:00Z');
const gates=[];let deferReact=false;
const elements=Object.fromEntries(['chart','onsetChart','weatherChart'].map(id=>[id,{
 id,hidden:id==='onsetChart'||id==='weatherChart',data:null,layout:{xaxis:{},shapes:[]},
 removeListener(){},on(){},_fullLayout:{xaxis:{range:[]}}
}]));
const context=vm.createContext({hourMs:hour,$:id=>elements[id],Plotly:{
 react(el,traces,layout){el.data=traces;el.layout=layout;el.hidden=false;
  return deferReact?new Promise(resolve=>gates.push(()=>resolve(el))):Promise.resolve(el);},
 relayout(el,changes){for(const [key,value] of Object.entries(changes)){
  if(key.endsWith('.range')){const axis=key.slice(0,-6);(el.layout[axis]||={}).range=value;el._fullLayout.xaxis.range=value;}
  else if(key==='shapes')el.layout.shapes=value;
 }return Promise.resolve(el);}
}});
vm.runInContext(readFileSync('history.js','utf8'),context);
const iso=t=>new Date(t).toISOString();
const layout=()=>({margin:{},xaxis:{type:'date'},shapes:[]});

// Models with different valid extents share the union, and exact zero counts.
await context.renderTimeline(elements.chart,[{x:[iso(base),iso(base+4*hour)],y:[0,2]}],layout(),'hourly');
assert.deepEqual([...context.timelineRange()],[iso(base),iso(base+4*hour)]);
await context.renderTimeline(elements.weatherChart,[{x:[iso(base+hour),iso(base+6*hour)],y:[3,0]}],layout(),'hourly');
assert.deepEqual([...context.timelineRange()],[iso(base),iso(base+6*hour)]);

// An older daily onset series does not widen a range once hourly data exist.
context.resetTimeline();
await context.renderTimeline(elements.onsetChart,[{x:[iso(base-3*day),iso(base-day)],y:[0,.2]}],layout(),'onset');
await context.renderTimeline(elements.chart,[{x:[iso(base),iso(base+2*hour)],y:[0,1]}],layout(),'hourly');
assert.deepEqual([...context.timelineRange()],[iso(base),iso(base+2*hour)]);

// When every hourly series is missing, use finite onset data. All missing has no invented range.
context.resetTimeline();
await context.renderTimeline(elements.chart,[{x:[iso(base),iso(base+hour)],y:[null,NaN]}],layout(),'hourly');
assert.equal(context.timelineRange(),null);
await context.renderTimeline(elements.onsetChart,[{x:[iso(base-day),iso(base)],y:[0,.3]}],layout(),'onset');
assert.deepEqual([...context.timelineRange()],[iso(base-day),iso(base)]);

// Resetting a zoom restores the current data union after async chart renders.
context.resetTimeline();
deferReact=true;
const first=context.renderTimeline(elements.chart,[{x:[iso(base),iso(base+2*hour)],y:[0,2]}],layout(),'hourly');
const second=context.renderTimeline(elements.weatherChart,[{x:[iso(base-hour),iso(base+3*hour)],y:[1,3]}],layout(),'hourly');
gates[1]();await Promise.resolve();await Promise.resolve();
gates[0]();deferReact=false;
await Promise.all([first,second]);
elements.chart._fullLayout.xaxis.range=[iso(base),iso(base+hour)];
elements.chart.timelineHandler&&context.syncTimeline.call(elements.chart,{'xaxis.range[0]':iso(base),'xaxis.range[1]':iso(base+hour)});
assert.equal(vm.runInContext('timelineZoom!==null',context),true);
context.syncTimeline.call(elements.chart,{'xaxis.autorange':true});
assert.equal(vm.runInContext('timelineZoom===null',context),true);
assert.deepEqual([...context.timelineRange()],[iso(base-hour),iso(base+3*hour)]);

const html=readFileSync('index.html','utf8');
assert.ok(!html.includes('historyWeeks'));
assert.ok(!readFileSync('history.js','utf8').includes('historyWeeks'));
console.log('Shared point axes fit finite available data, prefer hourly SILAM over older onset history, and reset cleanly.');
