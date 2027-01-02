# Issue #22 live weather and chart diagnosis

## Production proxy probe

The main-branch publish at 2027-01-02 12:48 UTC ran the current `scripts/probe_live_silam.mjs` against `silam-proxy.skoldmobile.workers.dev` at 59.33000 N, 18.07000 E. The GitHub Actions run is [Publish current frontend over latest SILAM snapshot, run 53298433895](https://github.com/mskoldSU/PollenMonitor/actions/runs/53298433895).

| Region/query | Result | Rows and UTC range | `X-SILAM-Run` |
|---|---|---|---|
| Northern Europe concentration | HTTP 200, 2.729 s | 120, 2026-12-30 01:00 to 2027-01-04 00:00 | absent |
| Northern Europe phenology | HTTP 200, 2.922 s | 120, 2026-12-30 01:00 to 2027-01-04 00:00 | absent |
| Northern Europe weather | HTTP 400, `Invalid query` | unavailable | absent |
| Europe concentration | HTTP 200, 1.947 s | 192, 2026-12-30 01:00 to 2027-01-07 00:00 | absent |
| Europe phenology | HTTP 200, 4.487 s | 192, 2026-12-30 01:00 to 2027-01-07 00:00 | absent |
| Europe weather | HTTP 400, `Invalid query` | unavailable | absent |

The browser and probe send the exact weather variables `temp_2m,relat_humid_2m,prec_rate,windspeed_10m`, with region, coordinates, `time=all`, `timeStride=1`, and `accept=csv`; neither sends `vertCoord`. Current `cloudflare-worker.js` accepts that query and adds `X-SILAM-Run` after reading the regional forecast catalog. Since live successful pollen requests also lack that header, the deployed Worker is stale or differs from the checked-in source. This is direct evidence of a source/deployment mismatch, while the exact reason for the old Worker’s 400 remains unavailable until its deployment is updated or inspected.

The PR test workflow also runs `scripts/probe_live_silam.mjs` against both the proxy and the corresponding direct upstream Best Time Series URL. Its workflow log records status, response body on errors, CSV headers, units, timestamps, latency, and proxy headers. Direct upstream results are intentionally not inferred from the proxy response.

## Worker deployment

This PR does not deploy Worker code or change Cloudflare settings. To update the live proxy, deploy the complete repository-root `cloudflare-worker.js` file to the existing Worker serving `silam-proxy.skoldmobile.workers.dev`, keeping its current route/domain and bindings. Then run:

```sh
node scripts/probe_live_silam.mjs
```

Confirm that both weather queries return HTTP 200 with the four expected CSV columns and units, valid hourly timestamps, and `X-SILAM-Run`; confirm the pollen requests also expose the run header. The Worker change validates the weather allowlist as an unordered set, while still rejecting extra, duplicate, or unsupported variables.

## Point chart range

The History weeks selector no longer controls the point charts. The shared range is the union of timestamps with finite values from the loaded hourly point series, including zero. Older onset history remains available and is plotted inside that range; it sets the range only when every hourly series has no finite data. If all plotted series are missing, the range is left to Plotly rather than filled with invented time or values. Zoom and reset use the current selection’s loaded traces, and a selection reset discards prior extent state.
