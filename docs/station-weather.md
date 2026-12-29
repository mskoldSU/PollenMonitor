# Station pollen and Open-Meteo weather

Choose a station, year, and inclusive date range in **Stations**. The **Observed pollen** and **Weather** buttons share the same range. Changing the station or pollen type retains the dates. **Reset dates** restores today minus five through the selected station’s last available forecast date for the current Swedish calendar year. For a past year it restores April 1–14 as a spring starting point. Both views can span New Year, and the browser loads adjacent annual files only when needed. The map and its SILAM weather remain separate.

## Pollen classes and dates

The [Pollenrapporten OpenAPI schema](https://api.pollenrapporten.se/openapi.json) documents inclusive upper bounds in `/v1/pollen-types`: `thresholdLow`, `thresholdMedium`, `thresholdHigh`, and `thresholdVeryHigh`. The archive saves them per taxon along with the source labels from `/v1/pollen-level-definitions`. The daily `/v1/pollen-count` response defines five measured classes. Its count descriptions correspond to levels 0, 1, 3, 5 and 7. Levels 2, 4 and 6 are intermediate forecast classes and have no documented daily concentration interval. A live check for grass found 30 classified as moderate and 80 as high, exactly its respective upper bounds. Birch, grass and Cladosporium have different thresholds and are covered by the tests.

The plots use the documented inclusive intervals. A positive concentration with missing or invalid thresholds is shown in grey and labeled “Thresholds unavailable.” A reading above the last published bound is shown in grey and labeled “Above published range” since the schema does not define a higher daily class. Days with no observations remain blank and the period after the last reading is shaded. Measured zero has its own symbol. The translucent bars and square-root tick positions at 0, 10, 100, 1,000 and 10,000 follow `plot_ts` in the supplied R reference. Axis labels and hover values are in particles/m³.

Pollen observations are labeled by their original Europe/Stockholm dates. The charts use UTC instants internally, with labeled date ticks at Stockholm local noon. The same day can be 23, 24 or 25 hours wide. Weather hovers identify the valid UTC hour and retrieval time.

![Malmö grass observations with taxon-specific concentration bands](images/station-pollen.png)

## Open-Meteo data and provenance

The workflow uses the station coordinates from Pollenrapporten, requests UTC and metres per second, and stores the raw weather codes for later use. Returned coordinates may be model grid coordinates. The [Forecast API](https://open-meteo.com/en/docs) provides all 12 requested fields. The [Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) provides the fields below apart from precipitation probability in the tested ERA5 responses.

| Field | Unit | Interpretation |
| --- | --- | --- |
| `temperature_2m` | °C | Instantaneous |
| `relative_humidity_2m` | % | Instantaneous |
| `precipitation_probability` | % | Probability of total precipitation over the preceding hour; absent from ERA5 |
| `vapour_pressure_deficit` | kPa | Instantaneous |
| `wind_speed_10m` | m/s | Instantaneous |
| `precipitation` | mm | Total precipitation, including snow water equivalent and showers. Stored separately for onset model inputs. |
| `rain` | mm, shown as mm/h | Rain accumulated in the preceding hour; excludes showers and snow |
| `cloud_cover_low` | % | Instantaneous |
| `wind_direction_10m` | degrees | Direction wind comes from |
| `wind_gusts_10m` | m/s | Maximum in the preceding hour |
| `direct_radiation` | W/m² | Direct radiation on the horizontal plane, averaged over the preceding hour |
| `weather_code` | WMO code | Weather condition at or during the preceding hour, depending on phenomenon |

The importer batches up to four locations at a time, verifies response coordinates, hourly alignment and units, and uses bounded retries and pacing. The [public API limits](https://open-meteo.com/en/pricing) are 600 weighted calls per minute, 5,000 per hour, 10,000 per day and 300,000 per month. Long ranges and many variables can count as multiple calls. The public endpoint is for noncommercial use and needs no key. The data are attributed to Open-Meteo and ERA5 (Copernicus Climate Change Service) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

The 06:00 workflow requests ten past UTC days, the current day and fifteen forward days from the Forecast API. It backfills the full available calendar year from ERA5 for the current year and previously archived pollen years, and retries holes on later runs. ERA5 is documented as roughly five days behind. The importer asks through six UTC days ago and revisits a recent overlap. Open-Meteo model output bridges that delay. The published series prefers ERA5, then recent past model output, then the retained forecast, by valid hour. When a higher priority partial response would replace a more complete lower priority row, that lower priority row is retained. ERA5's undefined probability is an exception and remains null whenever ERA5 is selected. Conflicting model sources are retained separately in storage; malformed responses cannot erase saved hours.

Each weather record keeps its source, valid hour and retrieval time. The composite Forecast API does not expose a single issuance time for the values used here. The durable archive retains the latest accepted forecast and separately saves the first forecast retrieved for each hour when it falls within 24 hours of retrieval. Recent model data and ERA5 can supersede the chart's displayed forecast without overwriting the first-day record. These are all model values; no weather station measurements are implied.

Cloud cover and precipitation probability summaries require every expected Swedish local hour. Rain and precipitation probability belong to the hour ending at their reported time, including the hour ending at midnight. Rain is drawn as a step and fill across that hour. Wind arrows represent the circular mean when at least 75% of the interval has direction data. They point downwind. On longer date ranges or narrow screens, the charts thin tick labels and annotations for readability. Background colours distinguish data sources. The solid grey line marks now and a dashed boundary marks the start of forecast data when it falls inside the chart.

![Stockholm weather panels across New Year](images/station-weather.png)

The supplied `Alnus2026-03-20.html` and `function.R` were reviewed together. The weather view uses the reference's two-column arrangement on wide screens, then stacks the six panels on narrower screens. It follows the reference's steel-blue series, dashed grey gusts, and zero baselines for temperature, humidity, radiation and VPD. The six panels retain their reading order with the deferred heat-sum panel omitted. The reference report also overlays hourly and forecast pollen. This viewer uses only archived daily pollen observations and official taxon bounds. It groups by Swedish calendar date for consistency with the pollen API. UTC valid times and source details remain available on hover.

## Storage and failure handling

The `station-weather-archive-v1` GitHub Release retains the latest three complete compressed snapshots. The independent `station-pollen-archive-v1` release retains the pollen archive. An API outage falls back to the last saved weather data, and a first-run weather outage leaves pollen and the forecast map available. Weather is also omitted from Pages if packaging it would exceed the 950 MB site limit; the release snapshot remains available.

- `stations/weather-metadata.json` indexes available station IDs by UTC year and gives the variable order, units, source names, endpoints and attribution.
- `stations/<UTC-year>/<station-id>/weather.json` stores a first hour offset from Jan 1 UTC followed by contiguous hourly rows. Each row gives the source index and retrieval timestamp index, then the values in metadata order. Missing hourly rows and missing fields are null.
- Pollen uses its source’s Swedish calendar year and a separate file. Normal viewing uses only static Pages files; first-day forecast archives remain in the release snapshots.

## Verification and limitations

A December 29, 2026 import covered 23 locations with no missing hourly rows in the selected published series. Both Stockholm and Kiruna had 8,568 ERA5 hours and 192 Open-Meteo forecast or recent model hours in 2026. ERA5 covered January 1 through December 23 UTC. The Forecast API supplied the bridge and extended through January 7, 2027 at 23:00 UTC. In a separate probe, December 24 was present on the ERA5 time axis but its entire day was null; this confirmed the need to check values as well as timestamps.

| Published UTC file year | Stations | Hourly rows |
| --- | ---: | ---: |
| 2025 | 23 | 201,480 |
| 2026 | 23 | 201,480 |
| 2027 through Jan 7 | 23 | 3,864 |

Weather adds 20.32 MB to Pages and uses 6.75 MB per compressed snapshot for this sample. The local forecast and station preview totals about 202.17 MB including pollen, against the 950 MB final build limit. These sizes increase as more years are retained.

The offline tests verify taxon boundaries, neutral classes, zero and missing values, reference tick spacing, date defaults and crossover, DST, aligned axes, rain hour intervals, units, source selection, API failure and reruns. Chromium verified both station views, date reset and range retention, the two-column and mobile layouts, static files across year end, graceful weather unavailability, and the existing forecast plots and map.

Issue #8 extends the current-season reset to the actual station forecast horizon and adds total precipitation to the hourly archive while retaining rain as a separate field. The initial validation above describes the earlier ten-day implementation. See [Station M7 onset probabilities](station-onset.md) for the migrated archive and [Station pollen model forecasts](station-pollen-models.md) for the comparison overlays.
