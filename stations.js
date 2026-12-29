'use strict';

function initStationViewer() {
  const byId = id => document.getElementById(id);
  const tabs = [byId('mapTab'), byId('stationsTab')];
  const panels = tabs.map(tab => byId(tab.getAttribute('aria-controls')));
  const station = byId('stationSelect');
  const taxon = byId('stationTaxon');
  const year = byId('stationYear');
  const start = byId('stationStart');
  const status = byId('stationStatus');
  const chart = byId('stationChart');
  const controls = byId('stationControls');
  const files = new Map();
  const dayMs = 86400000;
  let metadataRequest;
  let renderId = 0;

  async function getJSON(path) {
    const response = await fetch(path, {cache: 'no-cache'});
    if (!response.ok) throw Error(`HTTP ${response.status}`);
    const value = await response.json();
    if (value.schema !== 1) throw Error('Unsupported station file format');
    return value;
  }

  function metadata() {
    metadataRequest ??= getJSON('./stations/metadata.json').catch(error => {
      metadataRequest = null;
      throw error;
    });
    return metadataRequest;
  }

  function fileFor(id, selectedYear) {
    const path = `./stations/${selectedYear}/${encodeURIComponent(id)}/pollen.json`;
    if (!files.has(path)) {
      files.set(path, getJSON(path).then(file => {
        if (file.regionId !== id || String(file.year) !== selectedYear)
          throw Error('Station file does not match the selection');
        return file;
      }).catch(error => {
        files.delete(path);
        throw error;
      }));
    }
    return files.get(path);
  }

  function clearChart() {
    chart.hidden = true;
    if (chart.data) Plotly.purge(chart);
  }

  function setOptions(select, options) {
    const previous = select.value;
    select.replaceChildren(...options.map(([value, name]) => new Option(name, value)));
    if (options.some(([value]) => value === previous)) select.value = previous;
  }

  function setCatalog(meta) {
    if (!controls.disabled) return;
    const named = catalog => Object.entries(catalog).sort((a, b) => a[1].name.localeCompare(b[1].name, 'sv'));
    setOptions(station, named(meta.stations).map(([id, item]) => [id, item.name]));
    setOptions(taxon, named(meta.taxa).map(([id, item]) => [id, item.name]));
    setOptions(year, Object.keys(meta.years).sort().reverse().map(key => [key, key]));
    const preferred = Object.entries(meta.stations).find(([, item]) => item.name === 'Stockholm');
    if (preferred) station.value = preferred[0];
    controls.disabled = !year.value;
  }

  async function draw({stationId, resetDate = false} = {}) {
    const generation = ++renderId;
    clearChart();
    status.textContent = 'Loading observed pollen…';
    try {
      const meta = await metadata();
      if (generation !== renderId || panels[1].hidden) return;
      setCatalog(meta);
      if (stationId && Object.hasOwn(meta.stations, stationId)) station.value = stationId;
      if (!year.value) {
        status.textContent = 'No observation years have been archived yet.';
        return;
      }
      const selectedYear = year.value;
      const coverage = meta.years[selectedYear];
      start.min = `${selectedYear}-01-01`;
      start.max = coverage.through;
      if (resetDate || !start.value || !start.validity.valid) start.value = start.min;
      const stationIdSelected = station.value;
      const file = coverage.stationsWithData.includes(stationIdSelected)
        ? await fileFor(stationIdSelected, selectedYear) : {series: {}};
      if (generation !== renderId || panels[1].hidden) return;

      const firstDay = Date.parse(start.min);
      const from = (Date.parse(start.value) - firstDay) / dayMs;
      const to = (Date.parse(start.max) - firstDay) / dayMs;
      const observations = new Map(file.series[taxon.value] ?? []);
      const x = [], y = [];
      for (let day = from; day <= to; day++) {
        x.push(new Date(firstDay + day * dayMs).toISOString().slice(0, 10));
        y.push(observations.get(day) ?? null);
      }
      const measured = y.filter(value => value !== null).length;
      const selection = `${station.selectedOptions[0].text} · ${taxon.selectedOptions[0]?.text ?? 'Pollen'}`;
      if (!measured) {
        status.textContent = `${selection} · No observations from ${start.value} to ${start.max}.`;
        return;
      }
      if (typeof Plotly === 'undefined') throw Error('Plotting library unavailable');
      status.textContent = `${selection} · ${measured} of ${x.length} days measured.`;
      chart.hidden = false;
      await Plotly.react(chart, [{
        type: 'scatter', mode: 'lines+markers', name: selection, x, y,
        marker: {size: 4, color: '#155c8a'}, line: {color: '#155c8a'},
        connectgaps: false, hovertemplate: '%{x|%Y-%m-%d}<br>%{y} particles/m³<extra></extra>',
      }], {
        margin: {l: 72, r: 24, t: 12, b: 55},
        xaxis: {type: 'date', title: 'Date (Europe/Stockholm)',
          range: [new Date(Date.parse(start.value) - dayMs / 2), new Date(Date.parse(start.max) + dayMs / 2)]},
        yaxis: {title: 'Daily concentration (particles/m³)', rangemode: 'tozero'},
      }, {responsive: true, displaylogo: false});
    } catch (error) {
      if (generation !== renderId) return;
      clearChart();
      status.textContent = 'Station observations are unavailable. Try opening the Stations tab again.';
      console.warn('Station viewer:', error);
    }
  }

  function activate(index, stationId) {
    tabs.forEach((tab, i) => {
      tab.setAttribute('aria-selected', String(i === index));
      tab.tabIndex = i === index ? 0 : -1;
      panels[i].hidden = i !== index;
    });
    if (index === 1) {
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
  for (const select of [station, taxon, year, start])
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
