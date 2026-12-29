# Pollenrapporten station observations

The **Stations** tab shows daily measured concentrations. Pick a station, pollen or spore type, year, and first date to display. The date filter only changes the chart. The purple markers on the **Map** tab open the station's series without changing the selected SILAM grid point. The map layer menu can hide the station markers.

## Source and terms

The [PLUPP Open Pollen API documentation](https://api.pollenrapporten.se/docs) and its [OpenAPI schema](https://api.pollenrapporten.se/openapi.json) identify the following endpoints.

| Endpoint | Data used |
| --- | --- |
| `GET /v1/regions` | Stable UUID, Swedish name and coordinates. The coordinate-free national forecast entry, Sverige, is excluded. No trap model, station relocation history or instrument metadata is provided here. |
| `GET /v1/pollen-types` | Stable UUID, source label and whether the source advertises counts. The catalog includes fungal spores. |
| `GET /v1/pollen-count` | Daily `dailyCount`, `technicalError`, `date`, `regionId` and `pollenId`. |

Date filters are inclusive Swedish calendar dates. The API returns timestamps in Europe/Stockholm, so the exporter uses the date as supplied. The museum describes a [Burkard volumetric sampling method](https://www.nrm.se/natur--och-miljoovervakning/pollenovervakning/pollenrapporten/sa-gor-vi-prognoserna) and [daily concentrations per cubic metre](https://www.nrm.se/natur--och-miljoovervakning/pollenovervakning/pollenrapporten/halter-och-risker). The viewer uses particles/m³ for pollen grains and fungal spores. Station coordinates are the current ones supplied for each region ID.

All three endpoints responded without authentication. The API documents offset and limit pagination and returns total, offset and count on each page. Requests with a limit of 10,000 succeeded. No numeric service rate limit is published or was returned by the sampled responses. Fetches are serial, with a 25-second timeout and up to three attempts for transient errors. The museum asks clients to avoid parallel bulk downloads and unnecessary repeat requests. [API terms and attribution](https://www.nrm.se/natur--och-miljoovervakning/pollenovervakning/pollenrapporten/lokal-pollenprognos/anvanda-vara-oppna-data)

Data source is the **Palynological Laboratory, Swedish Museum of Natural History**. The published station archive is repackaged under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The archive changes the representation of the data and keeps the source's numeric values.

## Refresh, recovery and file format

The existing 06:00 Europe/Stockholm workflow refreshes a rolling window covering the last 21 dates and any gap since the last successful run. It fetches the full year from January 1 on bootstrap, on year rollover, and at least weekly. After the initial season import, it seeds the preceding calendar year on a subsequent run if needed. In January it checks the preceding year at least weekly, and revisits other archived years as they become due after 31 days, one historical year per run. Set `station_year` in the workflow dispatch to refresh an entire additional calendar year. Local use with Python 3.9 or later and the system time zone database:

```sh
python3 scripts/station_pollen.py --archive /tmp/station-pollen.json.gz --site /tmp/site/stations --year 2025
python3 scripts/station_pollen.py --archive /tmp/station-pollen.json.gz --site /tmp/site/stations --publish-only
python3 scripts/test_station_pollen.py
```

GitHub Release `station-pollen-archive-v1` holds complete compressed snapshots of every retained year. The workflow uploads each new snapshot under a unique name, then keeps the latest seven. The temporary Actions artifact only transfers publishable files to the Pages job. If the API fails or pagination cannot be verified, the release is left intact and Pages serves the previous station archive. Before the first successful archive, the map can deploy and the Stations tab reports that observations are unavailable.

Rows are keyed by region, pollen type and date. Identical duplicates collapse to one row, and conflicting duplicates invalidate the fetch. Later verified numeric values replace earlier values, including corrections to or from zero. Absent rows, technical errors and null values cannot erase earlier measurements. This preserves observations during partial upstream responses but also means that an upstream withdrawal expressed by omission or a technical error requires separate reconciliation. The API does not expose a change feed or deletion marker. Year metadata records the latest retrieval and full refresh times plus the end of the requested coverage. The end of the last measurement can be earlier.

- `stations/metadata.json` holds the catalogs, source information, available years, coverage, and the station IDs with files for each year.
- `stations/<year>/<region-id>/pollen.json` contains sparse pairs of `[zero-based day of year, concentration]` by taxon ID. Missing days have no pair. A value of zero is a measurement. The browser requests one station file at a time.
- The station and year directory can hold separate data files for other sources later.

The reference `Alnus2026-03-20.html` was unavailable in the checkout. The station viewer follows the existing application layout and uses Plotly.

## Verification

A live import on December 29, 2026 returned 23 stations and 15 taxa with valid observations in both years.

| Requested dates | Source rows | Valid daily observations | Measured zeros | Dates with at least one valid measurement |
| --- | ---: | ---: | ---: | --- |
| 2025-01-01 to 2025-12-31 | 71,862 | 66,598 | 53,616 | 2025-01-01 to 2025-12-31 |
| 2026-01-01 to 2026-12-29 | 73,875 | 68,279 | 55,002 | 2026-01-01 to 2026-12-14 |

Stockholm is at 59.365610° N, 18.059640° E. An independent one-day request for April 15, 2026 agreed with the archive for all 15 Stockholm taxa, including alder at 1, willow at 21, and birch and hazel at 0 particles/m³.

The two observation years add approximately 1.09 MB to a local 180.75 MB forecast snapshot, for about 181.85 MB total against the existing 950 MB Pages build limit. The durable compressed archive for those years is about 95 kB.

See [station weather and chart documentation](station-weather.md) for Open-Meteo data, date controls and pollen level plots.
