import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

const source = readFileSync(new URL('../station-charts.js', import.meta.url), 'utf8');
const chart = runInNewContext(source + '\nStationCharts');
const same = (value, expected) => assert.deepEqual(JSON.parse(JSON.stringify(value)), JSON.parse(JSON.stringify(expected)));

const birch = [10,100,1000,15000], grass = [10,30,80,1000], clado = [2000,4000,10000,40000];
for (const [bounds, cases] of [
  [birch, [[0,'None'],[10,'Low'],[11,'Moderate'],[100,'Moderate'],[101,'High'],[1000,'High'],[1001,'Very high'],[15000,'Very high'],[15001,'Above published range']]],
  [grass, [[30,'Moderate'],[31,'High'],[80,'High'],[81,'Very high']]],
  [clado, [[1999,'Low'],[2001,'Moderate'],[4001,'High'],[10001,'Very high']]],
  [[null, 100, 1000, 10000], [[3,'Thresholds unavailable']]],
]) for (const [value, outcome] of cases) assert.equal(chart.level(value, bounds).label, outcome);

const now = Date.parse('2026-12-29T05:00Z');
same(chart.rangeFor('2026', now, '2027-01-13T00:00:00Z'), ['2026-12-24','2027-01-13']);
same(chart.rangeFor('2025', now), ['2025-04-01','2025-04-14']);
same(chart.rangeFor('2027', Date.parse('2026-12-31T23:15Z')), ['2026-12-27','2027-01-01']);
const ms = 3600000;
assert.equal((chart.localHour('2026-03-30') - chart.localHour('2026-03-29')) / ms, 23);
assert.equal((chart.localHour('2026-10-26') - chart.localHour('2026-10-25')) / ms, 25);
const days = chart.daysBetween('2026-12-28','2027-01-02');
const values = chart.pollenSeries(days, [{year:2026,series:{a:[[361,0],[362,81]]}},
  {year:2027,series:{a:[[0,100]]}}], 'a', '2026-12-29');
same(values, [0,81,null,null,null,null]);
same(chart.pollenSeries(days, [{year:2027,series:{a:[[0,4]]}}], 'a','2027-01-01'), [null,null,null,null,4,null]);
const pollen = chart.pollenPlot(days, values, grass, {}, now);
same(pollen.traces[0].y, [0,9,null,null,null,null]);
same(pollen.traces[1].y, [0,null,null,null,null,null]);
assert.equal(pollen.layout.yaxis.tickvals[0], 0);
same(pollen.layout.yaxis.ticktext, ['0', '10']);
assert.equal(pollen.traces[0].opacity, 0.4);
assert.equal(pollen.layout.shapes[0].x0, '2026-12-29T23:00:00.000Z');
assert.equal(pollen.layout.shapes[0].x1, pollen.layout.xaxis.range[1]);
assert.equal(chart.circularMean([350,10]) < 0.001, true);
assert.equal(chart.circularMean([0,180]), null);

for (const [date, count] of [['2026-03-29',23], ['2026-10-25',25]]) {
  const first = chart.localHour(date);
  const rows = Array.from({length:count}, (_, index) => ({time:first+(index+1)*ms, value:index}));
  assert.equal(chart.dailyWeather(rows, row=>row.value,true).get(date).length, count);
  assert.equal(chart.dailyWeather(rows.slice(1), row=>row.value,true).has(date), false);
}
const weather = chart.weatherPlot(days, [
  {year:2026, firstHour:8759, retrievedAt:['2026-12-28T05:00:00Z'], hours:[[1,0,4,0.3]]},
  {year:2027, firstHour:0, retrievedAt:['2026-12-29T05:00:00Z'], hours:[[2,0,5,null]]},
], {variables:['temperature_2m','rain'],sources:['ERA5','Recent','Forecast']}, now, false, true);
same(weather.layout.xaxis.range, pollen.layout.xaxis.range);
same(weather.layout.xaxis6.range, pollen.layout.xaxis.range);
same(weather.layout.xaxis.domain, weather.layout.xaxis3.domain);
same(weather.layout.yaxis.domain, weather.layout.yaxis2.domain);
assert.notEqual(weather.layout.xaxis.domain[0], weather.layout.xaxis2.domain[0]);
assert.equal(weather.traces[0].y[weather.traces[0].x.indexOf('2026-12-31T23:00:00.000Z')], 4);
assert.equal(weather.traces[0].y[weather.traces[0].x.indexOf('2027-01-01T00:00:00.000Z')], 5);
const rain = weather.traces[3];
const rainStart = rain.y.indexOf(0.3);
same(rain.x.slice(rainStart, rainStart + 2), ['2026-12-31T22:00:00.000Z', '2026-12-31T23:00:00.000Z']);
same(rain.y.slice(rainStart, rainStart + 3), [0.3, 0.3, null]);
assert.equal(weather.traces.length, 7);
console.log('Station chart data, taxon bounds, shared axes and date/DST behavior passed.');

const modelSource = readFileSync(new URL('../station-forecast-charts.js', import.meta.url), 'utf8');
const models = runInNewContext(source + '\n' + modelSource + '\nStationForecastCharts');
const dateKey = 't';
const stamp = ['2026-12-30T00:00:00Z','2026-12-30T05:30:00Z'];
const input = [{year:2027, vintages:[stamp], series:{t:{
  regional:[[0,16,0],[1,0,0]], europe:[[0,36,0],[2,121,0]], cams:[[0,9,0]],
}}}];
assert.equal(models.pollenSources(input,dateKey,false).europe.size, 1);
assert.equal(models.pollenSources(input,dateKey,true).europe.size, 2);
const overlay = chart.pollenPlot(days, values, grass, {}, now);
assert.equal(models.addPollen(overlay,days,input,dateKey,now,{silam:true,cams:true,overlap:false,daily:true}), 4);
assert.ok(overlay.layout.yaxis.range[1] > 11);
assert.ok(overlay.traces.some(trace => trace.name?.includes('SILAM Europe') && trace.y.includes(11)));
for (const [date,hours] of [['2026-03-29',23],['2026-10-25',25]]) {
  const localStart = chart.localHour(date);
  const points = new Map(Array.from({length:hours}, (_,i) =>
    [localStart+(i+1)*ms,{value:i,vintage:stamp}]));
  const mean = models.dailyMeans(points,[date],true);
  assert.equal(mean[0].hours,hours);
  assert.equal(mean[0].value,(hours-1)/2);
  points.delete(localStart+ms);
  assert.equal(models.dailyMeans(points,[date],true).length,0);
}
const current = models.onsetPlot(days,[
  {year:2026,series:{hazel:{'2026-12-31':[null,0.9,['era5_seamless'],'after-risk']}}},
  {year:2027,series:{hazel:{'2027-01-01':[0.1,0.1,['forecast'],'risk'],'2027-01-02':[null,null,[],'unavailable']}}},
],now,false);
same(current.layout.xaxis.range,pollen.layout.xaxis.range);
assert.equal(current.available,2);
assert.equal(current.traces.length,2);
assert.ok(current.traces[1].y.includes(0.1) && current.traces[1].y.includes(null));
assert.ok(current.traces.every(trace => trace.x.includes(null)));
console.log('Pollen vintage presentation, daily means, new-season breaks and onset axes passed.');
