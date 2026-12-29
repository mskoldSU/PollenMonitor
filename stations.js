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
  const controls = byId('stationControls');
  const files = new Map();
  const compact = matchMedia('(max-width: 600px)');
  const weatherGrid = matchMedia('(min-width: 1060px)');
  const options = {responsive: true, displayModeBar: false};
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
    return [...new Set(days.map(date => date.slice(0, 4)).concat(kind === 'weather' ? [
      new Date(StationCharts.localHour(days[0])).getUTCFullYear().toString(),
      new Date(StationCharts.localHour(StationCharts.dayOffset(days.at(-1), 1))).getUTCFullYear().toString(),
    ] : []))];
  }

  async function draw({stationId, resetDate = false} = {}) {
    const generation = ++renderId;
    const selectedMode = mode;
    const isPollen = selectedMode === 'pollen';
    const target = isPollen ? chart : weatherChart;
    const message = isPollen ? status : weatherStatus;
    const current = () => generation === renderId && !panels[1].hidden;
    target.hidden = true;
    message.textContent = isPollen ? 'Loading observed pollen…' : 'Loading station weather…';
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
      if (resetDate || !start.value || !end.value) {
        const [first, last] = StationCharts.rangeFor(year.value, now);
        start.value = first;
        end.value = last;
      }
      if (start.value > end.value || Date.parse(end.value) - Date.parse(start.value) > 370 * 86400000) {
        message.textContent = 'Choose a start date before or equal to the end date, within 371 days.';
        return;
      }
      const days = StationCharts.daysBetween(start.value, end.value);
      const id = station.value;
      const selectedTaxon = taxon.value;
      let plot;
      if (isPollen) {
        const years = selectedYears(days, selectedMode)
          .filter(key => meta.years[key]?.stationsWithData.includes(id));
        const values = await Promise.all(years.map(key => fileFor(id, key, selectedMode)));
        if (!current()) return;
        const measurements = StationCharts.pollenSeries(days, values, selectedTaxon, StationCharts.localDay(now));
        const bounds = meta.taxa[selectedTaxon].upperBounds;
        const measured = measurements.filter(value => value !== null).length;
        const legend = StationCharts.legend(bounds, measurements.some(value =>
          value !== null && StationCharts.level(value, bounds).label === 'Above published range'));
        setLegend(byId('stationLevels'), legend);
        message.textContent = `${meta.stations[id].name} · ${meta.taxa[selectedTaxon].name} · ` +
          (measured ? `${measured} of ${days.length} days measured.` : 'No observations in this date range.');
        plot = StationCharts.pollenPlot(days, measurements, bounds, meta.pollenLevels, now, compact.matches);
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
      target.hidden = false;
      await Plotly.react(target, plot.traces, plot.layout, options);
      if (current()) await Plotly.Plots.resize(target);
    } catch (error) {
      if (!current()) return;
      target.hidden = true;
      message.textContent = isPollen ? 'Station observations are unavailable.' : 'Station weather is unavailable.';
      console.warn('Station viewer:', error);
    }
  }

  function selectView(next) {
    mode = next;
    byId('stationPollenView').hidden = mode !== 'pollen';
    byId('stationWeatherView').hidden = mode !== 'weather';
    byId('stationTaxonControl').hidden = mode !== 'pollen';
    byId('stationPollenTab').setAttribute('aria-pressed', String(mode === 'pollen'));
    byId('stationWeatherTab').setAttribute('aria-pressed', String(mode === 'weather'));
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
  for (const [tabId, kind] of [['stationPollenTab', 'pollen'], ['stationWeatherTab', 'weather']]) {
    byId(tabId).addEventListener('click', () => {
      selectView(kind);
      draw();
    });
  }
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
