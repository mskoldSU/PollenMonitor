'use strict';

const StationForecastCharts = (() => {
  const hour = 3600000;
  const iso = time => new Date(time).toISOString();
  const colors = {regional: '#126b87', europe: '#7651a3', cams: '#293d63'};
  const labels = {regional: 'SILAM Northern Europe', europe: 'SILAM Europe', cams: 'CAMS Europe'};
  const onsetLabels = {birch: 'Birch M7', hazel: 'Hazel M7 (provisional)'};
  const weatherLabels = {era5_seamless: 'ERA5-Seamless', recent: 'Recent Open-Meteo model',
    forecast: 'Open-Meteo forecast'};

  const onsetTaxa = Object.freeze({
    '2a2a2a2a-2a2a-4a2a-aa2a-2a313a323332': 'birch',
    '2a2a2a2a-2a2a-4a2a-aa2a-2a313a323233': 'hazel',
  });
  const onsetTaxon = id => Object.hasOwn(onsetTaxa,id) ? onsetTaxa[id] : undefined;

  function pollenSources(files, taxon, overlap) {
    const sources = {};
    for (const file of files) {
      const base = Date.UTC(file.year, 0, 1);
      for (const [source, rows] of Object.entries(file.series[taxon] ?? {})) {
        const points = sources[source] ??= new Map();
        for (const [offset, value, issue] of rows)
          points.set(base + offset * hour, {value, vintage: file.vintages[issue]});
      }
    }
    if (!overlap && sources.europe && sources.regional) {
      for (const time of sources.regional.keys()) sources.europe.delete(time);
    }
    return sources;
  }

  function dailyMeans(points, days, preceding) {
    return days.flatMap(date => {
      const start = StationCharts.localHour(date);
      const end = StationCharts.localHour(StationCharts.dayOffset(date, 1));
      const hours = (end - start) / hour;
      const records = Array.from({length: hours}, (_, i) =>
        points.get(start + (i + Number(preceding)) * hour));
      if (records.some(row => !row)) return [];
      const value = records.reduce((sum, row) => sum + row.value, 0) / hours;
      const vintages = [...new Set(records.map(row => vintageText(row.vintage)))];
      return [{time: StationCharts.localHour(date, 12), value, hours, vintages, date}];
    });
  }

  function vintageText([issue, retrieved]) {
    const time = stamp => iso(Date.parse(stamp));
    return issue ? `Issued ${time(issue)}` : `Retrieved ${time(retrieved)} (issue time unavailable)`;
  }

  function addPollen(plot, days, files, taxon, now, options) {
    const series = pollenSources(files, taxon, options.overlap);
    const start = StationCharts.localHour(days[0]);
    const end = StationCharts.localHour(StationCharts.dayOffset(days.at(-1), 1));
    let maximum = 0;
    let visible = 0;
    for (const [source, points] of Object.entries(series)) {
      if ((source === 'cams' && !options.cams) || (source !== 'cams' && !options.silam)) continue;
      const rows = [...points].filter(([time,row]) => time >= start && time <= end && Number.isFinite(row.value))
        .sort(([a],[b]) => a-b);
      if (!rows.length) continue;
      visible += rows.length;
      const classes = new Map();
      for (const [time, row] of rows) {
        const historical = time < now;
        const trace = classes.get(historical) ?? {x: [], y: [], customdata: [], last: null};
        if (trace.last && (time - trace.last[0] !== hour ||
            row.vintage.join() !== trace.last[1].vintage.join())) {
          trace.x.push(iso(time)); trace.y.push(null); trace.customdata.push(null);
        }
        trace.x.push(iso(time));
        trace.y.push(Math.sqrt(row.value));
        trace.customdata.push([row.value, vintageText(row.vintage), iso(Date.parse(row.vintage[1]))]);
        trace.last = [time,row];
        classes.set(historical,trace);
        maximum = Math.max(maximum, row.value);
      }
      for (const [historical, trace] of classes) {
        delete trace.last;
        plot.traces.push({...trace, type: 'scatter', mode: 'lines+markers', connectgaps: false,
          name: `${labels[source]} · ${historical ? 'archived' : 'forecast'}`,
          legendgroup: source, line: {color: colors[source], dash: historical ? 'dot' : 'solid', width: 1.6},
          marker: {size: trace.y.length > 200 ? 1 : 3.5, color: colors[source]},
          hovertemplate: '%{x|%d %b %Y %H:%M} UTC<br>%{customdata[0]} grains/m³<br>%{customdata[1]}<br>Response saved %{customdata[2]}<extra>%{fullData.name}</extra>'});
      }
      if (options.daily) {
        const means = dailyMeans(points, days, source !== 'cams');
        if (means.length) plot.traces.push({
          type: 'scatter', mode: 'markers', name: `${labels[source]} · daily mean`, legendgroup: source,
          x: means.map(row => iso(row.time)), y: means.map(row => Math.sqrt(row.value)),
          customdata: means.map(row => [row.date,row.value,row.hours,
            row.vintages.length === 1 ? row.vintages[0] : `${row.vintages.length} selected vintages`]),
          marker: {size: 9, color: colors[source], symbol: 'diamond-open'},
          hovertemplate: '%{customdata[0]} · %{customdata[2]} hours<br>%{customdata[1]} grains/m³<br>%{customdata[3]}<extra>%{fullData.name}</extra>',
        });
      }
    }
    if (visible) {
      plot.layout.yaxis.title = 'Concentration (grains/m³)';
      if (Math.sqrt(maximum) >= plot.layout.yaxis.range[1]) {
        const range = Math.min(Math.sqrt(15000), Math.sqrt(maximum) * 1.05);
        const ticks = StationCharts.pollenTicks(range);
        Object.assign(plot.layout.yaxis, ticks, {range: [0,range]});
      }
      plot.layout.showlegend = true;
      plot.layout.legend = {orientation:'h', x:0, y:-0.24};
      plot.layout.margin.b = 115;
    }
    return visible;
  }

  function onsetPlot(days, files, now, compact, selectedTaxon) {
    const dates = days.flatMap((date,i) => i>0 && date.endsWith('-01-01') ? [null,date] : [date]);
    const times = dates.map(date => date ? iso(StationCharts.localHour(date,12)) : null);
    const traces = [];
    const observed = new Set();
    let available = 0;
    if (Object.hasOwn(onsetLabels,selectedTaxon)) {
      const taxon = selectedTaxon;
      const label = onsetLabels[taxon];
      const rows = Object.assign({}, ...files.map(file => file.series[taxon] ?? {}));
      const values = dates.map(date => Number.isFinite(rows[date]?.[1]) ? rows[date][1] : null);
      available += values.filter(Number.isFinite).length;
      for (let i=0; i<dates.length; i++) if (Number.isFinite(values[i])) observed.add(dates[i]);
      const customdata = dates.map(date => {
        const row = rows[date];
        if (!row || row[1] === null) return null;
        return [date,row[0] ?? '—',row[2].map(source => weatherLabels[source] ?? source).join(', ') || 'Outside risk window',
          row[4] ?? '—', row[5] ? `Outside fit range: ${row[5].split('|').join(', ')}` : '',
          files.find(file => file.year === Number(date.slice(0,4)))?.builtAt ?? '—'];
      });
      const forecast = dates.map(date => rows[date]?.[2].includes('forecast') ||
        (rows[date]?.[3] === 'before-risk' && StationCharts.localHour(date) > now));
      for (const modeled of [false,true]) {
        const y = values.map((value,i) => forecast[i] === modeled ? value : null);
        if (!y.some(value => value !== null)) continue;
        traces.push({type: 'scatter', mode: 'lines+markers', connectgaps: false, x: times, y,
          name: `${label} · ${modeled ? 'forecast' : 'historical model'}`, customdata,
          marker: {size: 4}, line: {color: taxon === 'birch' ? '#126b87' : '#985835',
            dash: modeled ? 'dash' : 'solid', width: 2},
          hovertemplate: '%{customdata[0]}<br>P(onset): %{y:.5f}<br>Daily hazard: %{customdata[1]}<br>%{customdata[2]}<br>Weather retrieved %{customdata[3]}<br>%{customdata[4]}<br>Built %{customdata[5]}<extra>%{fullData.name}</extra>'});
      }
    }
    if (!traces.length) traces.push({type:'scatter',mode:'lines',x:times,y:dates.map(() => null),showlegend:false});
    const shapes = [];
    for (let i=0; i<days.length; i++) {
      if (observed.has(days[i])) continue;
      const start = days[i];
      while (i+1<days.length && !observed.has(days[i+1])) i++;
      const end = StationCharts.dayOffset(days[i],1);
      shapes.push({type:'rect', xref:'x', yref:'paper', x0:iso(StationCharts.localHour(start)),
        x1:iso(StationCharts.localHour(end)), y0:0, y1:1, fillcolor:'#f1f2f3',
        line:{width:0},layer:'below'});
    }
    shapes.push(StationCharts.nowLine(now));
    return {traces, available, layout: {showlegend:true, legend:{orientation:'h', x:0, y:-0.2},
      margin:{l:80,r:24,t:20,b:96}, xaxis:StationCharts.axis(days,compact),
      yaxis:{title:'P(onset by date)',range:[0,1],fixedrange:true}, shapes}};
  }

  function phenologySources(files,taxon,field) {
    const sources = {};
    for (const file of files) {
      const base = Date.UTC(file.year,0,1);
      const series = file.phenology?.[taxon]?.[field] ?? {};
      for (const [source,rows] of Object.entries(series)) {
        const points = sources[source] ??= new Map();
        for (const [offset,value,vintage] of rows)
          points.set(base+offset*hour,{value,vintage:file.vintages[vintage]});
      }
    }
    return sources;
  }

  const sameVintage = (a,b) => a.vintage.join() === b.vintage.join();
  const fraction = value => Math.max(0,Math.min(1,value));

  function phenologyExtension(regional,europe,field) {
    const raw = new Map(), adjusted = new Map(), handovers = [];
    let anchor, previous;
    const entries = [...europe].sort(([a],[b]) => a-b);
    for (const [time,row] of entries) {
      const north = regional.get(time);
      if (north) {
        const nativeEnd = Date.parse(north.vintage[0]) + 48*hour;
        anchor = time === nativeEnd ? {time,north,europe:row} : null;
      } else {
        const reset = previous && (field === 'heatSum'
          ? row.value < previous.row.value-1e-8 : row.value > previous.row.value+1e-8);
        const sameSeason = previous &&
          StationCharts.localDay(time-1).slice(0,4) === StationCharts.localDay(previous.time-1).slice(0,4);
        if (!previous || time-previous.time !== hour || !sameSeason || reset ||
            (anchor && !sameVintage(anchor.europe,row))) anchor = null;
        if (anchor) {
          const value = field === 'heatSum' ? Math.max(0,anchor.north.value+row.value-anchor.europe.value)
            : fraction(anchor.north.value)*(anchor.europe.value === 0 ? 1 :
              Math.min(1,fraction(row.value)/fraction(anchor.europe.value)));
          if (previous.time === anchor.time) handovers.push(time);
          adjusted.set(time,{...row,value,native:row.value,anchor:anchor.time,regionalVintage:anchor.north.vintage,
            held:field === 'pollenLeft' && anchor.europe.value === 0});
        } else {
          raw.set(time,row);
        }
      }
      previous = {time,row};
    }
    return {raw,adjusted,handovers};
  }

  function phenologyPlot(days, files, taxon, field, now, compact, overlap) {
    const sources = phenologySources(files,taxon,field);
    const regional = sources.regional ?? new Map(), europe = sources.europe ?? new Map();
    const combined = overlap ? {raw:europe, adjusted:new Map(), handovers:[]}
      : phenologyExtension(regional,europe,field);
    const traces = [];
    const axis = StationCharts.axis(days,compact);
    const left = Date.parse(axis.range[0]), right = Date.parse(axis.range[1]);
    const pollenLeft = field === 'pollenLeft';
    const display = value => pollenLeft ? 100*fraction(value) : value;
    const units = pollenLeft ? '%' : ' deg_time';
    let available = 0, anchored = 0, held = false;
    for (const [points,name,color,derived] of [
      [regional,labels.regional,colors.regional,false],
      [combined.raw,labels.europe+' · native',colors.europe,false],
      [combined.adjusted,labels.europe+' · anchored',colors.europe,true],
    ]) {
      const tracesByAge = new Map();
      for (const [time,row] of [...points].sort(([a],[b]) => a-b)) {
        if (time < left || time > right || !Number.isFinite(row.value)) continue;
        const past = time < now;
        const trace = tracesByAge.get(past) ?? {x:[],y:[],customdata:[],last:null};
        if (trace.last && (time-trace.last.time !== hour || !sameVintage(row,trace.last.row))) {
          trace.x.push(null); trace.y.push(null); trace.customdata.push(null);
        }
        trace.x.push(iso(time));
        trace.y.push(display(row.value));
        const provenance = derived ? `Europe native value: ${display(row.native)}${units}<br>`+
          `Anchored at ${iso(row.anchor)} · ${vintageText(row.regionalVintage)}`+
          (row.held ? '<br>Northern Europe value held because European pollen left started at zero' : '')
          : 'Native SILAM value';
        trace.customdata.push([vintageText(row.vintage),provenance]);
        trace.last = {time,row};
        tracesByAge.set(past,trace);
        available++;
        if (derived) anchored++;
        held ||= Boolean(row.held);
      }
      for (const [past,trace] of tracesByAge) {
        delete trace.last;
        traces.push({...trace,name:`${name} · ${past ? 'archived' : 'forecast'}`,type:'scatter',
          mode:'lines+markers',connectgaps:false,marker:{size:3,color},
          line:{color,width:1.75,dash:past ? 'dot' : derived ? 'dash' : 'solid'},
          hovertemplate:`%{x|%d %b %Y %H:%M} UTC<br>%{y:.5g}${units}<br>%{customdata[0]}<br>%{customdata[1]}<extra>%{fullData.name}</extra>`});
      }
    }
    if (!traces.length) traces.push({x:[left,right].map(iso),y:[null,null],type:'scatter',showlegend:false});
    const handovers = combined.handovers.filter(time => time >= left && time <= right);
    const shapes = handovers.map(time => ({...StationCharts.nowLine(time),
      line:{dash:'dash',color:colors.europe,width:1}}));
    shapes.push(StationCharts.nowLine(now));
    return {traces,available,anchored,held,handovers,layout:{
      showlegend:true, legend:{orientation:'h',x:0,y:-0.24},margin:{l:80,r:24,t:16,b:110},
      xaxis:axis,yaxis:pollenLeft ? {title:'Pollen left (%)',range:[0,100],fixedrange:true}
        : {title:'Heat sum (deg_time)',rangemode:'tozero',fixedrange:true},shapes,
    }};
  }

  return {addPollen, dailyMeans, pollenSources, onsetPlot, onsetTaxon, phenologyPlot, phenologyExtension};
})();
