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
  const dateLabels = new Intl.DateTimeFormat('en-GB', {timeZone: 'UTC', day: 'numeric', month: 'short'});
  const localDay = time => dateParts.format(time);
  const iso = time => new Date(time).toISOString();
  const dayOffset = (date, offset) => iso(Date.parse(date) + offset * day).slice(0, 10);

  function localHour(date, local = 0) {
    // Stockholm is UTC+1 or UTC+2. Resolve at the requested hour, including on DST days.
    const nominal = Date.parse(date) + local * hour;
    const candidate = nominal - hour;
    return Number(hourParts.format(candidate)) === local ? candidate : candidate - hour;
  }

  function rangeFor(year, now = Date.now(), forecastThrough) {
    const today = localDay(now);
    if (year === today.slice(0, 4)) {
      const last = Date.parse(forecastThrough ?? '');
      return [dayOffset(today, -5), Number.isFinite(last) && last > now ? localDay(last) : today];
    }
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
      ticktext: ticks.map(date => dateLabels.format(Date.parse(date))),
      range: [iso(localHour(days[0])), iso(localHour(dayOffset(days.at(-1), 1)))],
      title: 'Date (Europe/Stockholm)', automargin: true,
    };
  }

  const nowLine = (now, xref = 'x', yref = 'paper') => ({
    type: 'line', xref, yref, x0: iso(now), x1: iso(now),
    y0: 0, y1: 1, line: {color: '#666c73', width: 1.25},
  });

  function pollenTicks(top) {
    const ticks = [0, 10, 100, 1000, 10000, 15000].filter(value => Math.sqrt(value) <= top);
    return {tickmode: 'array', tickvals: ticks.map(Math.sqrt), ticktext: ticks.map(String)};
  }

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
    const timeAxis = axis(days, compact);
    const missingFrom = values.findLastIndex(value => value !== null) + 1;
    const shapes = [];
    if (missingFrom < days.length) shapes.push({
      type: 'rect', xref: 'x', yref: 'paper', x0: iso(localHour(days[missingFrom])), x1: timeAxis.range[1],
      y0: 0, y1: 1, fillcolor: '#f1f2f3', line: {width: 0}, layer: 'below',
    });
    shapes.push(nowLine(now));
    const top = Math.min(Math.sqrt(15000), Math.sqrt(Math.max(12, ...values)) * 1.05);
    return {
      traces: [{
        type: 'bar', x, y: values.map(value => value === null ? null : Math.sqrt(value)),
        showlegend: false,
        width: days.map(date => (localHour(dayOffset(date, 1)) - localHour(date)) * 0.9),
        marker: {color: values.map(value => value === null ? neutral.color : level(value, bounds).color)},
        opacity: 0.4,
        customdata, hovertemplate,
      }, {
        type: 'scatter', mode: 'markers', x, y: values.map(value => value === 0 ? 0 : null),
        showlegend: false,
        marker: {symbol: 'circle-open', color: classes[0].color, size: 6}, cliponaxis: false,
        customdata, hovertemplate,
      }],
      layout: {showlegend: false, margin: {l: 80, r: 24, t: 12, b: 55}, xaxis: timeAxis,
        yaxis: {title: 'Daily concentration (particles/m³)', range: [0, top],
          fixedrange: true, ...pollenTicks(top)},
        shapes},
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

  function weatherPlot(days, files, meta, now, compact = false, wide = false) {
    const rows = weatherHours(files, days);
    const column = Object.fromEntries(meta.variables.map((name, i) => [name, i]));
    const read = key => row => row.values?.[column[key]] ?? null;
    const sourceColors = ['#e8eef5', '#e9f2ed', '#f7eedc'];
    const traces = [];
    const annotations = [];
    const shapes = [];
    const xaxis = axis(days, compact);
    const layout = {showlegend: false, hovermode: 'closest',
      margin: {l: 63, r: 24, t: 35, b: 26}, annotations, shapes};
    const panelList = [
      {title: '2 m air temperature (°C)', baseline: true,
        lines: [['temperature_2m', 'Air temperature', '°C']]},
      {title: '10 m wind speed and gusts (m/s)',
        lines: [['wind_speed_10m', 'Wind speed', 'm/s'], ['wind_gusts_10m', 'Gusts', 'm/s', true]]},
      {title: 'Rain (mm/h) and precipitation probability (%)',
        lines: [['rain', 'Rain, preceding hour', 'mm/h']]},
      {title: '2 m relative humidity (%)', range: [0, 100], baseline: true,
        lines: [['relative_humidity_2m', 'Relative humidity', '%']]},
      {title: 'Direct radiation (W/m²) and low cloud cover (%)', baseline: true,
        lines: [['direct_radiation', 'Direct radiation', 'W/m²']]},
      {title: 'Vapour pressure deficit (kPa)', baseline: true,
        lines: [['vapour_pressure_deficit', 'Vapour pressure deficit', 'kPa']]},
    ];
    const columns = wide ? 2 : 1;
    const rowCount = panelList.length / columns;
    const gridGaps = wide ? 0.21 : 0.20;
    const tickSet = new Set(xaxis.tickvals);
    const probability = dailyWeather(rows, read('precipitation_probability'), true);
    const lowCloud = dailyWeather(rows.slice(0, -1), read('cloud_cover_low'));

    const sourceBands = [];
    for (let first = 0, i = 1; i < rows.length; i++) {
      if (rows[i].source === rows[first].source && i < rows.length - 1) continue;
      if (rows[first].source !== undefined) sourceBands.push({
        start: rows[first].time, end: rows[i].time, source: rows[first].source,
        forecastStarts: first > 0 && rows[first].source === 2,
      });
      first = i;
    }

    function label(time, xref, yref, text, extras = {}) {
      annotations.push({x: iso(time), xref, yref, y: 0.93, showarrow: false,
        text, font: {size: 11, color: '#28343b'}, ...extras});
    }

    for (const [i, panel] of panelList.entries()) {
      const suffix = i ? i + 1 : '';
      const xref = `x${suffix}`, yref = `y${suffix}`;
      const xdomain = wide ? (i % 2 ? [0.56, 1] : [0, 0.44]) : [0, 1];
      const top = 1 - Math.floor(i / columns) / rowCount;
      const bottom = top - (1 - gridGaps) / rowCount;
      const yDomain = `${yref} domain`;
      const panelTitle = compact ? panel.title.replace(' and precipitation probability (%)', '')
        .replace(' and low cloud cover (%)', '') : panel.title;

      layout[`xaxis${suffix}`] = {...xaxis, title: undefined, anchor: yref, domain: xdomain,
        tickfont: {size: 10}, gridcolor: '#e0e5e8', matches: i ? 'x' : undefined};
      const maximum = Math.max(0, ...panel.lines.flatMap(([key]) => rows.map(read(key))));
      const range = panel.range ?? (i === 0 ? undefined : [0, Math.max(i === 5 ? 0.1 : 1, maximum) *
        (i === 1 ? 1.35 : i === 5 ? 1.08 : 1.22)]);
      layout[`yaxis${suffix}`] = {anchor: xref, domain: [bottom, top], fixedrange: true,
        nticks: 4, range, zeroline: false, automargin: true, ticksuffix: i === 3 ? '%' : undefined};
      annotations.push({x: 0, xref: `${xref} domain`, xanchor: 'left', y: 1.025, yref: yDomain,
        yanchor: 'bottom', showarrow: false, text: panelTitle, font: {size: 12, color: '#23343b'}});

      for (const band of sourceBands) {
        shapes.push({type: 'rect', xref, yref: yDomain, x0: iso(band.start), x1: iso(band.end), y0: 0, y1: 1,
          fillcolor: sourceColors[band.source], opacity: 0.45, line: {width: 0}, layer: 'below'});
        if (band.forecastStarts) shapes.push({type: 'line', xref, yref: yDomain, x0: iso(band.start),
          x1: iso(band.start), y0: 0, y1: 1, line: {color: '#89692c', dash: 'dash', width: 1}});
      }
      if (panel.baseline) shapes.push({type: 'line', xref: `${xref} domain`, yref, x0: 0, x1: 1,
        y0: 0, y1: 0, line: {color: '#707781', dash: 'dash', width: 1}});
      shapes.push(nowLine(now, xref, yDomain));

      for (const [key, name, unit, gust] of panel.lines) {
        const isRain = key === 'rain';
        const accessor = read(key);
        // Draw each rain value across the hour it describes. A missing hour breaks the area.
        const samples = isRain
          ? rows.slice(1).flatMap(row => [[row.time - hour, row], [row.time, row]])
          : rows.map(row => [row.time, row]);
        traces.push({type: 'scatter', mode: 'lines', xaxis: xref, yaxis: yref,
          x: samples.map(([time]) => iso(time)), y: samples.map(([, row]) => accessor(row)),
          connectgaps: false, line: {color: gust ? '#9a9da0' : 'steelblue', dash: gust ? 'dash' : 'solid',
            width: isRain ? 1.2 : 2},
          fill: isRain ? 'tozeroy' : undefined, fillcolor: isRain ? 'rgba(70, 130, 180, 0.30)' : undefined,
          customdata: samples.map(([, row]) => [iso(row.time).slice(0, 16).replace('T', ' '),
            meta.sources[row.source], row.retrieved]),
          hovertemplate: `%{customdata[0]} UTC<br>${name}: %{y} ${unit}<br>%{customdata[1]}<br>Retrieved %{customdata[2]}<extra></extra>`});
      }

      if (i === 1) {
        const wind = read('wind_direction_10m');
        const blockSize = Math.ceil((rows.length - 1) / (compact ? 12 : 20));
        for (let j = 0; j < rows.length - 1; j += blockSize) {
          const block = rows.slice(j, Math.min(j + blockSize, rows.length - 1));
          const angles = block.map(wind).filter(value => value !== null);
          const direction = angles.length >= block.length * 0.75 ? circularMean(angles) : null;
          if (direction !== null) label(block[Math.floor(block.length / 2)].time, xref, yDomain, '↑',
            {textangle: direction - 180, font: {size: 15, color: '#202830'}});
        }
      }
      if (i === 2 || i === 4) {
        for (const date of days) {
          const noon = localHour(date, 12);
          if (!tickSet.has(iso(noon))) continue;
          const values = (i === 2 ? probability : lowCloud).get(date);
          if (!values) continue;
          const percent = i === 2 ? Math.max(...values)
            : Math.round(values.reduce((a, b) => a + b, 0) / values.length);
          label(noon, xref, yDomain, `${percent}%`);
        }
      }
    }
    return {traces, layout, sourceColors, available: rows.some(row => row.values?.some(value => value !== null))};
  }

  return {dayOffset, daysBetween, localDay, localHour, rangeFor, level, legend,
    pollenSeries, pollenPlot, dailyWeather, circularMean, weatherHours, weatherPlot, axis, nowLine, pollenTicks};
})();
