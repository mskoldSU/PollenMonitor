# Daily SILAM map grids and live point series

## Map schema

`forecast/{regional,europe}/manifest.json` describes versioned daily Float32 gzip tiles. Each date uses the 24 hourly endpoints `+1` through `+24` from a 00 UTC run. Northern Europe publishes two dates; Europe publishes five. The tile planes are daily mean pollen concentration, endpoint `+24` heat sum, and endpoint `+24` pollen-left fraction. Concentration averages finite hours; all-missing cells remain NaN. State variables are not summed. NaN means missing and an exact zero stays zero.

The manifest records the source URL, model run, UTC dates and endpoint ranges, units, aggregation, missing convention, ranges, and per-day tile counts and bytes. The browser labels the selected day, model run, aggregation, units, and missing convention. Daily mean pollen is selectable alongside heat, pollen left, habitat, and P(onset). M7 onset remains a separate daily output.

Only pollen map fields are tiled for Pages. Hourly full-grid weather tiles are no longer exported. The daily NetCDF SILAM weather files, merged forecast weather inputs, M7 calculations, regional weather releases, station weather/pollen products, and permanent station archives retain their existing code paths.

## History and compatibility

The first forecast day from each successful full run becomes history after a newer run is published. Both domains retain up to seven previous calendar dates. Current forecast dates remain separate; Pages validation rejects duplicate or out-of-range history dates. Old hourly pollen history is aggregated to daily mean concentration and endpoint `+24` heat/pollen-left when a prior Pages artifact is available. If an artifact is missing or expired, its dates remain gaps. Old hourly weather map tiles are discarded because no weather map layer uses them. Daily M7 onset history is kept even if pollen-map history must be evicted to meet the Pages size ceiling. Station payloads are reserved before optional pollen history is evicted.

The Pages validator requires the daily schema, complete horizons, expected files, provenance, and no hourly full-grid weather tiles. The frontend-only publisher therefore rejects old hourly-schema snapshots; a full-data refresh must publish the matching daily schema first.

## Live point data

Point pollen concentration, heat sum, pollen-left, and weather are queried live through the existing SILAM proxy. No map tiles are a fallback for point charts. Northern Europe shows independent Northern Europe and Europe series over their actual available hours; Europe view requests only Europe. One model failure leaves the other series available. Missing intervals are represented as gaps. M7 onset charts continue to use their separate saved daily output. CSV fallback links remain available.

The `cloudflare-worker.js` source change exposes the latest catalog run on all requests and keeps pollen and weather queries on the Best Time Series endpoint. Best Time Series does not identify a source run on every row, so the browser labels the latest catalog run separately and notes that row-level provenance is unavailable. The deployed Worker was not changed. Its current response exposed only `X-SILAM-Region` and returned HTTP 400 for weather queries during this check. Deploying the Worker source update is required to expose `X-SILAM-Run` and serve the intended live weather Best Time Series. No Cloudflare settings or secrets were changed.

## Measurements

Read-only checks on 2027-01-02 at `59.33000° N, 18.07000° E` reached the deployed proxy for both models:

| Model | Live pollen rows | Coverage returned | Concentration latency | Heat/pollen-left latency | Units |
| --- | ---: | --- | ---: | ---: | --- |
| Northern Europe | 120 | 2026-12-30 01:00 to 2027-01-04 00:00 UTC | 1.57 s | 2.64 s | `number/m3`, `deg_time`, `1` |
| Europe | 192 | 2026-12-30 01:00 to 2027-01-07 00:00 UTC | 1.14 s | 3.35 s | `number/m3`, `deg_time`, `1` |

Neither pollen response contained a run identifier. Weather queries returned HTTP 400 (61 ms Northern Europe; 71 ms Europe) in the initial check. A later request received Cloudflare error 1010, so no additional diagnosis was possible from this environment. A non-blocking probe in the frontend publication workflow records per-query status, units, timestamps, run headers, and latency after the Worker change.

The last measured pre-change full Pages artifact is **773,228,929 bytes** (January 2027 baseline, recorded in `docs/frontend-publishing.md`). The post-change artifact cannot be measured until the first full main-branch refresh builds daily grids. That refresh writes actual per-domain/per-date tile sizes and component totals into its GitHub Actions summary with `scripts/pages_size_report.py`. No 24× compressed saving is assumed; measured daily Float32 gzip output will determine the actual saving.

## Tests

`test-daily-silam-maps.yml` runs Python tests for complete UTC endpoint validation, aggregation and missing values, tile round trips, legacy history migration and retention, Pages schema validation, and size reporting. Node tests cover daily map decoding and date joins, independent live model failures, square-root pollen axes, and weather gaps. The full workflow repeats these checks before building the site; the frontend-only workflow validates daily-schema compatibility before upload.
