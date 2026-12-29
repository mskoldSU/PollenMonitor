'use strict';

function initStationViewer() {
  const byId = id => document.getElementById(id);
  const tabs = [byId('mapTab'), byId('stationsTab')];
  const panels = tabs.map(tab => byId(tab.getAttribute('aria-controls')));
  const station = byId('stationSelect');
  const taxon = byId('stationTaxon');
  const year = byId('stationYear');
  const start = byId('stationStart');
  const end = byId('stationEnd');
  const status = byId('stationStatus');
  const chart = byId('stationChart');
  const weatherChart = byId('stationWeatherChart');
  const weatherStatus = byId('stationWeatherStatus');
  const phenology = [
    {field:'heatSum', label:'Heat sum'},
    {field:'pollenLeft', label:'Pollen left'},
  ];
  const emptyPollenMessage = 'No pollen or phenology data for this station, taxon and date range.';
  const modelStatus = byId('stationPollenModelStatus');
  const controls = byId('stationControls');
  const files = new Map();
  const compact = matchMedia('(max-width: 600px)');
  const weatherGrid = matchMedia('(min-width: 1060px)');
  const options = {responsive: true, displayModeBar: false};
  const views = {
    pollen: {button: 'stationPollenTab', panel: 'stationPollenView', target: chart, message: status, label: 'pollen observations'},
    weather: {button: 'stationWeatherTab', panel: 'stationWeatherView', target: weatherChart, message: weatherStatus, label: 'station weather'},
  };
  const pollenToggles = {silam: 'stationSilam', cams: 'stationCams', overlap: 'stationOverlap', daily: 'stationPollenDaily'};
  let renderId = 0;
  let mode = 'pollen';

  function getJSON(path) {
    if (!files.has(path)) {
      files.set(path, fetch(path, {cache: 'no-cache'}).then(async response => {
        if (!response.ok) throw Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (data.schema !== 1) throw Error('Unsupported station file format');
        return data;
      }).catch(error => {
        files.delete(path);
        throw error;
      }));
    }
    return files.get(path);
  }

  const metadata = () => getJSON('./stations/metadata.json');

  async function fileFor(id, selectedYear, kind) {
    const file = await getJSON(`./stations/${selectedYear}/${encodeURIComponent(id)}/${kind}.json`);
    if (file.regionId !== id || String(file.year) !== selectedYear)
      throw Error('Station file does not match the selection');
    return file;
  }

  function setOptions(select, options) {
    const previous = select.value;
    select.replaceChildren(...options.map(([value, name]) => new Option(name, value)));
    if (options.some(([value]) => value === previous)) select.value = previous;
  }

  function setCatalog(meta, now) {
    if (!controls.disabled) return;
    const named = catalog => Object.entries(catalog).sort((a, b) => a[1].name.localeCompare(b[1].name, 'sv'));
    setOptions(station, named(meta.stations).map(([id, item]) => [id, item.name]));
    setOptions(taxon, named(meta.taxa).map(([id, item]) => [id, item.name]));
    const years = new Set([...Object.keys(meta.years), StationCharts.localDay(now).slice(0, 4)]);
    setOptions(year, [...years].sort().reverse().map(key => [key, key]));
    const preferred = Object.entries(meta.stations).find(([, item]) => item.name === 'Stockholm');
    if (preferred) station.value = preferred[0];
    controls.disabled = !station.value || !taxon.value;
  }

  function setLegend(element, items) {
    element.replaceChildren(...items.map(item => {
      const row = document.createElement('span');
      const swatch = document.createElement('span');
      swatch.className = 'station-swatch';
      swatch.style.backgroundColor = item.color;
      row.append(swatch, item.label);
      return row;
    }));
  }

  function selectedYears(days, kind) {
    return [...new Set(days.map(date => date.slice(0, 4)).concat(['weather','pollen-models'].includes(kind) ? [
      new Date(StationCharts.localHour(days[0])).getUTCFullYear().toString(),
      new Date(StationCharts.localHour(StationCharts.dayOffset(days.at(-1), 1))).getUTCFullYear().toString(),
    ] : []))];
  }

  async function indexedFiles(id, days, kind) {
    const meta = await getJSON(`./stations/${kind}-metadata.json`);
    const result = await Promise.allSettled(selectedYears(days,kind).filter(key => meta.years[key]?.includes(id))
      .map(key => fileFor(id,key,kind)));
    return {files: result.filter(row => row.status === 'fulfilled').map(row => row.value),
      partial: result.some(row => row.status === 'rejected')};
  }

  async function draw({stationId, resetDate = false} = {}) {
    const generation = ++renderId;
    const selectedMode = mode;
    const isPollen = selectedMode === 'pollen';
    const {target, message, label} = views[selectedMode];
    const current = () => generation === renderId && !panels[1].hidden;
    target.hidden = true;
    message.textContent = `Loading ${label}…`;
    try {
      const now = Date.now();
      const meta = await metadata();
      if (!current()) return;
      setCatalog(meta, now);
      if (controls.disabled) {
        message.textContent = 'No stations are available.';
        return;
      }
      if (stationId && Object.hasOwn(meta.stations, stationId)) station.value = stationId;
      const id = station.value;
      if (resetDate || !start.value || !end.value) {
        let lastHour;
        if (year.value === StationCharts.localDay(now).slice(0,4)) {
          const weather = await getJSON('./stations/weather-metadata.json').catch(() => null);
          if (!current()) return;
          lastHour = Object.values(weather?.forecastThrough?.[id] ?? {})
            .sort((a,b) => Date.parse(a)-Date.parse(b)).at(-1);
          if (!lastHour) {
            const onset = await getJSON('./stations/onset-metadata.json').catch(() => null);
            if (!current()) return;
            const day = onset?.through?.[id];
            if (day) lastHour = new Date(StationCharts.localHour(day,12)).toISOString();
          }
        }
        const [first, last] = StationCharts.rangeFor(year.value, now, lastHour);
        start.value = first;
        end.value = last;
      }
      if (start.value > end.value || Date.parse(end.value) - Date.parse(start.value) > 370 * 86400000) {
        message.textContent = 'Choose a start date before or equal to the end date, within 371 days.';
        return;
      }
      const days = StationCharts.daysBetween(start.value, end.value);
      const selectedTaxon = taxon.value;
      let plot;
      const extraPlots = [];
      if (isPollen) {
        const years = selectedYears(days, selectedMode)
          .filter(key => meta.years[key]?.stationsWithData.includes(id));
        const settings = Object.fromEntries(Object.entries(pollenToggles).map(([key,control]) => [key,byId(control).checked]));
        const onsetModel = StationForecastCharts.onsetTaxon(selectedTaxon);
        const [observed, models, onset] = await Promise.all([
          Promise.allSettled(years.map(key => fileFor(id,key,'pollen'))),
          indexedFiles(id,days,'pollen-models').catch(() => null),
          onsetModel ? indexedFiles(id,days,'onset').catch(() => null) : null,
        ]);
        if (!current()) return;
        const values = observed.filter(row => row.status === 'fulfilled').map(row => row.value);
        const measurements = StationCharts.pollenSeries(days, values, selectedTaxon, StationCharts.localDay(now));
        const bounds = meta.taxa[selectedTaxon].upperBounds;
        const measured = measurements.filter(value => value !== null).length;
        const legend = StationCharts.legend(bounds, measurements.some(value =>
          value !== null && StationCharts.level(value, bounds).label === 'Above published range'));
        setLegend(byId('stationLevels'), legend);
        message.textContent = `${meta.stations[id].name} · ${meta.taxa[selectedTaxon].name} · ` +
          (measured ? `${measured} of ${days.length} days measured.` : 'No observations in this date range.') +
          (observed.some(row => row.status === 'rejected') ? ' Some observation files are unavailable.' : '');
        plot = StationCharts.pollenPlot(days, measurements, bounds, meta.pollenLevels, now, compact.matches);
        const visible = models && StationForecastCharts.addPollen(plot,days,models.files,selectedTaxon,now,settings);
        modelStatus.textContent = models === null ? 'Station pollen model files are unavailable.'
          : (visible ? 'Dotted lines show archived hourly model values. Solid lines show forecasts. Daily model means require every local hour.'
          : settings.cams || settings.silam ? 'No model values for these dates and this pollen type.' : '') +
            (models.partial ? ' Some model files are unavailable.' : '');
        if (onsetModel && onset) {
          const onsetPlot = StationForecastCharts.onsetPlot(days,onset.files,now,compact.matches,onsetModel);
          if (onsetPlot.available) extraPlots.push({key:'onset',plot:onsetPlot});
          if (onset.partial) modelStatus.textContent += ' Some onset files are unavailable.';
        }
        for (const panel of phenology) {
          const field = StationForecastCharts.phenologyPlot(days,models?.files ?? [],selectedTaxon,
            panel.field,now,compact.matches,settings.overlap);
          if (field.available) extraPlots.push({key:panel.field,plot:field});
        }
        const facets = [];
        const hasMeasurements = measurements.some(Number.isFinite);
        const hasOnset = extraPlots.some(item => item.key === 'onset');
        const hasPhenology = extraPlots.some(item => item.key === 'heatSum' || item.key === 'pollenLeft');
        if (hasMeasurements || visible) facets.push({key:'concentration',plot});
        const hasConcentration = facets.some(item => item.key === 'concentration');
        byId('stationLevels').hidden = !hasConcentration;
        byId('stationPollenChartNotes').hidden = !hasConcentration;
        facets.push(...extraPlots);
        if (!facets.length) {
          message.textContent = emptyPollenMessage +
            (models?.partial || onset?.partial || (onsetModel && !onset) || observed.some(row => row.status === 'rejected')
              ? ' Some source files were unavailable.' : '');
          target.hidden = true;
          modelStatus.textContent = '';
          return;
        }
        message.textContent = `${meta.stations[id].name} · ${meta.taxa[selectedTaxon].name}`;
        const figure = combineFacets(facets,days,now,compact.matches);
        plot = figure;
        modelStatus.textContent = [
          visible ? 'Dotted lines are archived; solid lines are forecasts.' : '',
          hasOnset ? 'P(onset) dashed lines use forecast weather; grey bands mark missing predictions.' : '',
          hasPhenology
            ? 'SILAM phenology hover shows source and handover details.' : '',
          models?.partial ? 'Some source files were unavailable.' : '',
          onsetModel && !onset ? 'Onset source files could not be loaded.' : '',
          onset?.partial ? 'Some onset source files were unavailable.' : '',
          observed.some(row => row.status === 'rejected') ? 'Some observation files were unavailable.' : '',
        ].filter(Boolean).join(' ');
        if (models === null) modelStatus.textContent = 'Some pollen model files could not be loaded.';
      } else {
        const weather = await getJSON('./stations/weather-metadata.json');
        if (!current()) return;
        const years = selectedYears(days, selectedMode).filter(key => weather.years[key]?.includes(id));
        const values = await Promise.all(years.map(key => fileFor(id, key, selectedMode)));
        if (!current()) return;
        plot = StationCharts.weatherPlot(days, values, weather, now, compact.matches, weatherGrid.matches);
        setLegend(byId('stationWeatherLegend'), weather.sources.map((label, index) =>
          ({label, color: plot.sourceColors[index]})));
        message.textContent = `${meta.stations[id].name} · ` +
          (plot.available ? 'Hourly model data. Hover timestamps are UTC.' : 'No weather data in this date range.');
      }
      if (typeof Plotly === 'undefined') throw Error('Plotting library unavailable');
      await Promise.all([[target,plot]].map(async ([element,figure]) => {
        if (!current()) return;
        element.hidden = false;
        await Plotly.react(element,figure.traces,{...figure.layout,width:element.clientWidth},options);
        if (current()) await Plotly.Plots.resize(element);
      }));
    } catch (error) {
      if (!current()) return;
      target.hidden = true;
      message.textContent = `Could not load ${label}.`;
      console.warn('Station viewer:', error);
    }
  }

  function combineFacets(facets,days,now,isCompact) {
    const weights = facets.map(({key}) => key === 'concentration' ? 1.35 : 1);
    const sum = weights.reduce((a,b) => a+b,0);
    const gap = isCompact ? 0.045 : 0.035;
    const usable = 1-gap*(facets.length-1);
    const heights = weights.map(weight => usable*weight/sum);
    let top = 1;
    const traces = [];
    const axes = {};
    const shapes = [];
    const legendGroups = new Set();
    const titles = {concentration:'Pollen (grains/m³)',onset:'P(onset)',heatSum:'Heat sum (deg_time)',pollenLeft:'Pollen left (%)'};
    facets.forEach(({key,plot},i) => {
      const axisName = i === 0 ? 'yaxis' : `yaxis${i+1}`;
      const ref = i === 0 ? 'y' : `y${i+1}`;
      const bottom = top-heights[i];
      axes[axisName] = {...plot.layout.yaxis, title:{text:titles[key],font:{size:isCompact?10:11}},
        domain:[bottom,top],anchor:'x',automargin:true,fixedrange:true};
      for (const trace of plot.traces) {
        const combined = {...trace,yaxis:ref};
        if (key === 'heatSum' || key === 'pollenLeft') {
          combined.showlegend = !legendGroups.has(trace.name);
          legendGroups.add(trace.name);
          combined.name = trace.name.replace('SILAM Northern Europe','North').replace('SILAM Europe','Europe');
        }
        traces.push(combined);
      }
      for (const shape of plot.layout.shapes ?? []) {
        if (shape.x0 === undefined) continue;
        const copy = {...shape};
        if (key === 'concentration' && copy.type === 'rect') {
          copy.yref = `${ref} domain`; copy.y0 = 0; copy.y1 = 1;
        } else if (copy.yref === 'paper') {
          copy.yref = `${ref} domain`; copy.y0 = 0; copy.y1 = 1;
        } else copy.yref = 'paper';
        shapes.push(copy);
      }
      top = bottom-gap;
    });
    const xaxis = StationCharts.axis(days,isCompact);
    xaxis.fixedrange = false;
    xaxis.showticklabels = true;
    xaxis.anchor = facets.length === 1 ? 'y' : `y${facets.length}`;
    xaxis.title = {text:'Date (Europe/Stockholm)',font:{size:11}};
    return {traces,layout:{height:Math.max(220,facets.reduce((total,facet) =>
      total+(facet.key==='concentration'?165:130),0)+60+(facets.length-1)*20),margin:{l:isCompact?68:88,r:18,t:12,b:48},
      showlegend:true,legend:{orientation:'h',x:0,y:1.04,font:{size:isCompact?9:10}},
      xaxis, ...axes,shapes,hovermode:'x unified'}};
  }

  function selectView(next) {
    mode = next;
    for (const [kind, view] of Object.entries(views)) {
      byId(view.panel).hidden = mode !== kind;
      byId(view.button).setAttribute('aria-pressed',String(mode === kind));
    }
    byId('stationTaxonControl').hidden = mode !== 'pollen';
  }

  function activate(index, stationId) {
    tabs.forEach((tab, i) => {
      tab.setAttribute('aria-selected', String(i === index));
      tab.tabIndex = i === index ? 0 : -1;
      panels[i].hidden = i !== index;
    });
    if (index === 1) {
      if (stationId) selectView('pollen');
      draw({stationId});
    } else {
      ++renderId;
      requestAnimationFrame(() => {
        if (!panels[0].hidden) window.dispatchEvent(new Event('resize'));
      });
    }
  }

  tabs.forEach((tab, i) => {
    tab.addEventListener('click', () => activate(i));
    tab.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? 1 : 1 - i;
      activate(next);
      tabs[next].focus();
    });
  });
  for (const [kind, view] of Object.entries(views)) {
    byId(view.button).addEventListener('click', () => {
      selectView(kind);
      draw();
    });
  }
  for (const control of Object.values(pollenToggles)) byId(control).addEventListener('change', () => draw());
  byId('stationReset').addEventListener('click', () => draw({resetDate: true}));
  const redrawStation = () => {
    if (!panels[1].hidden) draw();
  };
  compact.addEventListener('change', redrawStation);
  weatherGrid.addEventListener('change', redrawStation);
  for (const select of [station, taxon, year, start, end])
    select.addEventListener('change', () => draw({resetDate: select === year}));

  function attachMap(map, layerControl) {
    const layer = L.layerGroup().addTo(map);
    layerControl.addOverlay(layer, 'Pollen stations');
    byId('mapTab').addEventListener('click', () => map.invalidateSize());
    tabs.forEach(tab => tab.addEventListener('keydown', () => {
      if (!panels[0].hidden) map.invalidateSize();
    }));
    metadata().then(meta => {
      for (const [id, item] of Object.entries(meta.stations)) {
        if (!Number.isFinite(item.latitude) || !Number.isFinite(item.longitude)) continue;
        const icon = L.divIcon({className: 'pollen-station-marker', iconSize: [13, 13]});
        const marker = L.marker([item.latitude, item.longitude], {
          icon, title: `Pollen station: ${item.name}`, bubblingMouseEvents: false,
        }).addTo(layer);
        const popup = document.createElement('div');
        const name = document.createElement('strong');
        name.textContent = item.name;
        const open = document.createElement('button');
        open.type = 'button';
        open.textContent = 'View station observations';
        open.addEventListener('click', () => {
          marker.closePopup();
          activate(1, id);
          tabs[1].focus();
        });
        popup.append(name, document.createElement('br'), open);
        marker.bindPopup(popup);
      }
    }).catch(error => console.warn('Station markers unavailable:', error));
  }

  return {attachMap};
}
