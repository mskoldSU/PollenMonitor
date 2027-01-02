import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const context=vm.createContext({});
vm.runInContext(readFileSync('point-series.js','utf8'),context);
const regional=await context.independentSeries('regional',async model=>{
 if(model==='regional')return {rows:[[1,10]],run:'2027010200'};
 throw Error('Europe NCSS unavailable');
});
assert.equal(regional.regional.status,'fulfilled');
assert.deepEqual([...regional.regional.value.rows[0]],[1,10]);
assert.equal(regional.europe.status,'rejected');

const europe=await context.independentSeries('europe',async model=>{
 assert.equal(model,'europe');
 return {rows:[[1,20]],run:'2027010200'};
});
assert.deepEqual(Object.keys(europe),['europe']);
assert.equal(europe.europe.status,'fulfilled');

const html=readFileSync('index.html','utf8');
let plotted;
context.$=()=>null;
context.status=()=>{};
context.renderTimeline=(_,traces,layout)=>{plotted={traces,layout};};
const start=html.indexOf('function pointPollenAxis('),stop=html.indexOf('const proxy=',start);
vm.runInContext(html.slice(start,stop),context);
assert.equal(context.pointPollenAxis([0]).range[1],Math.sqrt(10));
assert.equal(context.pointPollenAxis([20000]).range[1],Math.sqrt(15000));
assert.ok(context.pointPollenAxis([20000]).ticktext.includes('15,000'));
const h=3600000;
context.plot([[h,0,20,.5],[2*h,1,21,.4]],'test',[[h,100,10,.9],[3*h,144,12,.8]],'Northern Europe');
assert.equal(plotted.traces.length,6);
assert.equal(plotted.traces[3].line.dash,'dash');
assert.equal(plotted.traces[3].customdata[0],100);
assert.equal(plotted.traces[4].customdata[0],10);
console.log('Live point series retain the available model when its comparison fails.');

// The live point view has no history selector or missing-interval shading.
assert.ok(!html.includes('id="historyWeeks"'));
assert.ok(!html.includes('No data · Past values'));
const timeline=vm.createContext({});
const panels={chart:{hidden:false},onsetChart:{hidden:false},weatherChart:{hidden:false}};
timeline.$=id=>panels[id];
timeline.hourMs=h;
vm.runInContext(readFileSync('history.js','utf8'),timeline);
const iso=n=>new Date(n*h).toISOString();
panels.chart.timelineKind='hourly';
panels.chart.timelineTraces=[{x:[iso(1),iso(2),iso(3)],y:[0,null,1]}];
panels.onsetChart.timelineKind='onset';
panels.onsetChart.timelineTraces=[{x:[iso(0),iso(24)],y:[0,1]}];
assert.deepEqual([...timeline.timelineRange()],[iso(1),iso(3)]);
assert.equal(timeline.missingBands,undefined);
assert.deepEqual(JSON.parse(JSON.stringify(timeline.combineHistory([[3*h,1]],[[h,0]],h))),[[h,0],[2*h,null],[3*h,1]]);
timeline.resetTimeline();
assert.equal(timeline.timelineRange(),null);
