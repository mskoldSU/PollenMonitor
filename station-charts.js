'use strict';

const StationCharts = (() => {
  const hour = 3600000;
  const day = 24 * hour;
  const zone = 'Europe/Stockholm';
  const dateParts = new Intl.DateTimeFormat('sv-SE', {
    timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
  });
  const hourParts = new Intl.DateTimeFormat('sv-SE', {
    timeZone: zone, hour: '2-digit', hourCycle: 'h23',
  });
  const localDay = time => dateParts.format(time);
  const iso = time => new Date(time).toISOString();
  const dayOffset = (date, offset) => iso(Date.parse(date) + offset * day).slice(0, 10);

  function localHour(date, local = 0) {
    // Stockholm is UTC+1 or UTC+2. Resolve at the requested hour, including on DST days.
    const nominal = Date.parse(date) + local * hour;
    const candidate = nominal - hour;
    return Number(hourParts.format(candidate)) === local ? candidate : candidate - hour;
  }

  function rangeFor(year, now = Date.now()) {
    const today = localDay(now);
    if (year === today.slice(0, 4)) return [dayOffset(today, -5), dayOffset(today, 7)];
    return [`${year}-04-01`, `${year}-04-14`];
  }

  function daysBetween(first, last) {
    return Array.from({length: Math.round((Date.parse(last) - Date.parse(first)) / day) + 1},
      (_, index) => dayOffset(first, index));
  }

  const classes = [
    {label: 'None', code: '0', color: '#6f7a82'},
    {label: 'Low', code: '1', color: '#2E8B57'},
    {label: 'Moderate', code: '3', color: '#F1C40F'},
    {label: 'High', code: '5', color: '#E67E22'},
    {label: 'Very high', code: '7', color: '#C0392B'},
    {label: 'Above published range', color: '#6f7a82'},
  ];
  const neutral = {label: 'Thresholds unavailable', color: '#6f7a82'};
  const validBounds = bounds => Array.isArray(bounds) && bounds.length === 4 &&
    bounds.every((value, i) => Number.isFinite(value) && value > (i ? bounds[i - 1] : 0));

  function level(value, bounds) {
    if (value === 0) return classes[0];
    if (!validBounds(bounds)) return neutral;
    const index = bounds.findIndex(bound => value <= bound);
    return index < 0 ? classes[5] : classes[index + 1];
  }

  function legend(bounds, aboveRange) {
    if (!validBounds(bounds)) return [classes[0], neutral];
    const items = classes.slice(0, aboveRange ? 6 : 5);
    return items.map((item, index) => {
      if (!index) return {...item, label: 'None · 0'};
      const upper = bounds[index - 1];
      const lower = bounds[index - 2];
      const interval = upper === undefined ? `> ${lower}`
        : lower === undefined ? `1–${upper}` : `${lower + 1}–${upper}`;
      return {...item, label: `${item.label} · ${interval} particles/m³`};
    });
  }

  function squareRootTicks(maximum) {
    const top = Math.sqrt(Math.max(1, maximum));
    const step = Math.max(1, Math.ceil(top / 5));
    const roots = Array.from({length: Math.floor(top / step) + 1}, (_, i) => i * step);
    if (roots.at(-1) < top && maximum > 1) roots.push(top);
    return {tickmode: 'array', tickvals: roots,
      ticktext: roots.map(root => Math.round(root ** 2).toLocaleString('en'))};
  }

  function pollenSeries(days, files, taxon, today) {
    const measurements = new Map();
    for (const file of files) {
      for (const [offset, value] of file.series[taxon] ?? [])
        measurements.set(dayOffset(`${file.year}-01-01`, offset), value);
    }
    return days.map(date => date <= today ? measurements.get(date) ?? null : null);
  }

  function axis(days, compact) {
    const step = Math.max(1, Math.ceil(days.length / (compact ? 7 : 14)));
    const ticks = days.filter((_, i) => i % step === 0);
    return {
      type: 'date', fixedrange: true, tickmode: 'array',
      tickvals: ticks.map(date => iso(localHour(date, 12))),
      ticktext: ticks.map(date => date.slice(5)),
      range: [iso(localHour(days[0])), iso(localHour(dayOffset(days.at(-1), 1)))],
      title: 'Date (Europe/Stockholm)', automargin: true,
    };
  }

  const nowLine = now => ({type: 'line', xref: 'x', yref: 'paper', x0: iso(now), x1: iso(now),
    y0: 0, y1: 1, line: {color: '#51467f', dash: 'dot', width: 1.5}});

  function pollenPlot(days, values, bounds, levelNames, now, compact = false) {
    const x = days.map(date => iso(localHour(date, 12)));
    const formatHover = value => {
      const reading = level(value, bounds);
      const sourceName = levelNames?.[reading.code];
      return sourceName ? `${reading.label} (${sourceName})` : reading.label;
    };
    const customdata = values.map((value, i) => value === null
      ? null : [days[i], value, formatHover(value)]);
    const hovertemplate = '%{customdata[0]}<br>%{customdata[1]} particles/m³<br>%{customdata[2]}<extra></extra>';
    return {
      traces: [{
        type: 'bar', x, y: values.map(value => value === null ? null : Math.sqrt(value)),
        width: days.map(date => (localHour(dayOffset(date, 1)) - localHour(date)) * 0.7),
        marker: {color: values.map(value => value === null ? neutral.color : level(value, bounds).color)},
        customdata, hovertemplate,
      }, {
        type: 'scatter', mode: 'markers', x, y: values.map(value => value === 0 ? 0 : null),
        marker: {symbol: 'circle-open', color: classes[0].color, size: 6}, cliponaxis: false,
        customdata, hovertemplate,
      }],
      layout: {showlegend: false, margin: {l: 80, r: 24, t: 12, b: 55}, xaxis: axis(days, compact),
        yaxis: {title: 'Daily concentration (particles/m³)', rangemode: 'tozero',
          fixedrange: true, ...squareRootTicks(Math.max(0, ...values))},
        shapes: [nowLine(now)]},
    };
  }

  function weatherHours(files, days) {
    const first = localHour(days[0]);
    const end = localHour(dayOffset(days.at(-1), 1));
    const rows = new Map();
    for (const file of files) {
      const base = Date.UTC(file.year, 0, 1) + file.firstHour * hour;
      const from = Math.max(0, (first - base) / hour);
      const to = Math.min(file.hours.length, (end + hour - base) / hour);
      for (let i = from; i < to; i++) {
        const row = file.hours[i];
        if (row) rows.set(base + i * hour, {source: row[0], retrieved: file.retrievedAt[row[1]], values: row.slice(2)});
      }
    }
    return Array.from({length: (end - first) / hour + 1}, (_, i) => {
      const time = first + i * hour;
      return {time, ...rows.get(time)};
    });
  }

  function dailyWeather(rows, accessor, precedingHour = false) {
    const groups = new Map();
    for (const row of rows) {
      const date = localDay(row.time - (precedingHour ? 1 : 0));
      const value = accessor(row);
      if (value !== null && value !== undefined) {
        if (!groups.has(date)) groups.set(date, []);
        groups.get(date).push(value);
      }
    }
    for (const [date, values] of groups) {
      const expected = (localHour(dayOffset(date, 1)) - localHour(date)) / hour;
      if (values.length !== expected) groups.delete(date);
    }
    return groups;
  }

  function circularMean(angles) {
    const rad = Math.PI / 180;
    const north = angles.reduce((sum, angle) => sum + Math.cos(angle * rad), 0);
    const east = angles.reduce((sum, angle) => sum + Math.sin(angle * rad), 0);
    return Math.hypot(north, east) < 1e-8 ? null : (Math.atan2(east, north) / rad + 360) % 360;
  }

  function weatherPlot(days, files, meta, now, compact = false) {
    const rows = weatherHours(files, days);
    const column = Object.fromEntries(meta.variables.map((name, i) => [name, i]));
    const read = key => row => row.values?.[column[key]] ?? null;
    const sourceColors = ['#e8eef5', '#e9f2ed', '#f7eedc'];
    const traces = [];
    const annotations = [];
    const shapes = [];
    const xaxis = axis(days, compact);
    const layout = {xaxis: {...xaxis, anchor: 'y6', showgrid: false}, showlegend: false, hovermode: 'closest',
      margin: {l: 80, r: 24, t: 12, b: 55}, annotations, shapes};
    const panels = [
      {title: '2 m temperature (°C)', baseline: true,
        lines: [['temperature_2m', 'Temperature', '°C', 'steelblue']]},
      {title: '10 m wind (m/s)',
        lines: [['wind_speed_10m', 'Wind speed', 'm/s', '#24638e'], ['wind_gusts_10m', 'Gusts', 'm/s', '#6b7280', 'dash']]},
      {title: 'Rain (mm/h)', lines: [['rain', 'Rain, preceding hour', 'mm/h', '#3179a6', 'solid', 'tozeroy']]},
      {title: '2 m humidity (%)', range: [0, 100],
        lines: [['relative_humidity_2m', 'Relative humidity', '%', '#248381']]},
      {title: 'Direct radiation (W/m²)', lines: [['direct_radiation', 'Direct radiation', 'W/m²', '#aa6d14']]},
      {title: 'VPD (kPa)', baseline: true, lines: [['vapour_pressure_deficit', 'Vapour pressure deficit', 'kPa', '#894785']]},
    ];
    const x = rows.map(row => iso(row.time));
    for (const [i, panel] of panels.entries()) {
      const id = i === 0 ? 'y' : `y${i + 1}`;
      const top = 1 - i / panels.length;
      layout[`yaxis${i ? i + 1 : ''}`] = {
        anchor: 'x', domain: [top - 0.133, top - 0.025], title: {text: panel.title, font: {size: 11}},
        fixedrange: true, nticks: 4, range: panel.range, rangemode: i === 0 ? 'normal' : 'tozero',
        zeroline: false, automargin: true,
      };
      if (panel.baseline) shapes.push({type: 'line', xref: 'paper', yref: id, x0: 0, x1: 1,
        y0: 0, y1: 0, line: {color: '#707781', dash: 'dash', width: 1}});
      for (const [key, label, unit, color, dash = 'solid', fill] of panel.lines) {
        traces.push({type: 'scatter', mode: 'lines', x, y: rows.map(read(key)), yaxis: id,
          connectgaps: false, line: {color, dash}, fill,
          customdata: rows.map(row => [meta.sources[row.source], row.retrieved]),
          hovertemplate: `%{x|%Y-%m-%d %H:%M} UTC<br>${label}: %{y} ${unit}<br>%{customdata[0]}<br>Retrieved %{customdata[1]}<extra></extra>`});
      }
    }

    function label(time, panel, text, extras = {}) {
      annotations.push({x: iso(time), xref: 'x', yref: 'paper', y: 1 - panel / 6 - 0.009,
        showarrow: false, text, font: {size: 10, color: '#33444e'}, ...extras});
    }
    const probability = dailyWeather(rows, read('precipitation_probability'), true);
    const lowCloud = dailyWeather(rows.slice(0, -1), read('cloud_cover_low'));
    const tickSet = new Set(xaxis.tickvals);
    for (const date of days) {
      const noon = localHour(date, 12);
      if (!tickSet.has(iso(noon))) continue;
      const prob = probability.get(date), cloud = lowCloud.get(date);
      if (prob) label(noon, 2, `${Math.max(...prob)}%`);
      if (cloud) label(noon, 4, `${Math.round(cloud.reduce((a, b) => a + b, 0) / cloud.length)}%`);
    }
    const wind = read('wind_direction_10m');
    const windStep = days.length <= 16 && !compact ? 12
      : Math.max(24, Math.ceil(days.length / (compact ? 7 : 14)) * 24);
    for (let i = 0; i < rows.length - 1; i += windStep) {
      const block = rows.slice(i, Math.min(i + windStep, rows.length - 1));
      const angles = block.map(wind).filter(value => value !== null);
      const direction = angles.length >= block.length * 0.75 ? circularMean(angles) : null;
      if (direction !== null) label(block[Math.floor(block.length / 2)].time, 1, '↑',
        {textangle: direction - 180, font: {size: 14, color: '#33444e'}});
    }

    let start = 0;
    for (let i = 1; i < rows.length; i++) {
      if (rows[i].source === rows[start].source && i < rows.length - 1) continue;
      const source = rows[start].source;
      if (source !== undefined) shapes.push({
        type: 'rect', xref: 'x', yref: 'paper', x0: x[start], x1: x[i], y0: 0, y1: 1,
        fillcolor: sourceColors[source], opacity: 0.55, line: {width: 0}, layer: 'below',
      });
      if (rows[i].source === 2 && i < rows.length - 1) shapes.push({
        type: 'line', xref: 'x', yref: 'paper', x0: x[i], x1: x[i], y0: 0, y1: 1,
        line: {color: '#89692c', dash: 'dash', width: 1},
      });
      start = i;
    }
    for (const tick of xaxis.tickvals) shapes.push({type: 'line', xref: 'x', yref: 'paper',
      x0: tick, x1: tick, y0: 0, y1: 1, line: {color: '#d8dfe3', width: 1}, layer: 'below'});
    shapes.push(nowLine(now));
    return {traces, layout, sourceColors, available: rows.some(row => row.values?.some(value => value !== null))};
  }

  return {dayOffset, daysBetween, localDay, localHour, rangeFor, level, legend,
    pollenSeries, pollenPlot, dailyWeather, circularMean, weatherHours, weatherPlot};
})();
