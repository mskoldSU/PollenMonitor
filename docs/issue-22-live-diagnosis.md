# Issue #22 live weather and chart diagnosis

## Production proxy probe

The main-branch publish at 2027-01-02 12:48 UTC ran the previous probe against `silam-proxy.skoldmobile.workers.dev` at 59.33000 N, 18.07000 E. It returned HTTP 400 for weather in both regions, and successful pollen/phenology responses lacked `X-SILAM-Run`. The GitHub Actions run is [Publish current frontend over latest SILAM snapshot, run 53298433895](https://github.com/mskoldSU/PollenMonitor/actions/runs/53298433895).

| Region/query | Result | Rows and UTC range | `X-SILAM-Run` |
|---|---|---|---|
| Northern Europe concentration | HTTP 200, 2.729 s | 120, 2026-12-30 01:00 to 2027-01-04 00:00 | absent |
| Northern Europe phenology | HTTP 200, 2.922 s | 120, 2026-12-30 01:00 to 2027-01-04 00:00 | absent |
| Northern Europe weather | HTTP 400, `Invalid query` | unavailable | absent |
| Europe concentration | HTTP 200, 1.947 s | 192, 2026-12-30 01:00 to 2027-01-07 00:00 | absent |
| Europe phenology | HTTP 200, 4.487 s | 192, 2026-12-30 01:00 to 2027-01-07 00:00 | absent |
| Europe weather | HTTP 400, `Invalid query` | unavailable | absent |

The browser and probe send the exact weather variables `temp_2m,relat_humid_2m,prec_rate,windspeed_10m`, with region, coordinates, `time=all`, `timeStride=1`, and `accept=csv`; neither sends `vertCoord`. Current `cloudflare-worker.js` accepts that query and adds `X-SILAM-Run` after reading the regional forecast catalog. The 12:48 responses therefore showed the endpoint running a stale or mismatched Worker. The precise reason for the old Worker’s 400 was not available.

At 2027-01-02 13:07 UTC, PR workflow [run 53301550148](https://github.com/mskoldSU/PollenMonitor/actions/runs/53301550148) reran the expanded probe. All six proxy requests returned HTTP 200 and `X-SILAM-Run: 2027010200`. Weather had the expected columns and units but direct upstream requests unexpectedly returned one timestamp in each region while proxy responses returned the full 120/192 rows.

A repeat at 13:11 UTC in [run 53301911964](https://github.com/mskoldSU/PollenMonitor/actions/runs/53301911964) returned HTTP 200 for all proxy and direct upstream weather requests. Regional requests each had 120 hourly rows from 2026-12-30 01:00 to 2027-01-04 00:00 UTC; Europe requests each had 192 rows through 2027-01-07 00:00 UTC. Proxy weather took 6.923 s regional and 9.199 s Europe; direct NCSS took 6.901 s and 9.290 s respectively. The one-row direct result was transient and did not reproduce. The endpoint became healthy between the 12:48 and 13:07 probes; this PR did not deploy the Worker.

## Worker deployment

This PR does not deploy Worker code or change Cloudflare settings. To update the live proxy, deploy the complete repository-root `cloudflare-worker.js` file to the existing Worker serving `silam-proxy.skoldmobile.workers.dev`, keeping its current route/domain and bindings. Then run:

```sh
node scripts/probe_live_silam.mjs
```

Confirm that both weather queries return HTTP 200 with the four expected CSV columns and units, valid hourly timestamps, and `X-SILAM-Run`; confirm the pollen requests also expose the run header. The Worker change validates the weather allowlist as an unordered set, while still rejecting extra, duplicate, or unsupported variables.

## Point chart range

The History weeks selector no longer controls the point charts. The shared range is the union of timestamps with finite values from the loaded hourly point series, including zero. Older onset history remains available and is plotted inside that range; it sets the range only when every hourly series has no finite data. If all plotted series are missing, the range is left to Plotly rather than filled with invented time or values. Zoom and reset use the current selection’s loaded traces, and a selection reset discards prior extent state.
