# SILAM history retention and display encoding benchmark

**Status:** Production stays on `silam-f32-gzip-v2`. This issue implements seven-day point-grid history retention and adds a reproducible, non-production encoding benchmark. No codec change is recommended from winter data alone.

## Retention and Pages size

On the January 1, 2027 Pages build (759,477,629 bytes), the live history index had ten dates per region. Retaining the seven prior calendar dates (December 25–31) removes 7,839,624 bytes and projects 751,638,005 bytes with the current encoding. The retention code excludes stale index entries, skips missing day directories, deduplicates dates across prior builds, and counts the station payload before evicting optional history. Station payloads, current forecasts, and archives are not truncated by this history pass.

## Encoding results

The available local netCDF inputs were both December 28, 2026: regional 800×750 for 48 hours and Europe 459×549 for 120 hours. Native forecast (64×64, 12-hour, gzip 6) and history (32×32, 24-hour, gzip 5) tile layouts were benchmarked. No active-season input could be recovered from the public catalog/direct file endpoint, so these results are winter-only. The full per-region, per-taxon, per-variable byte and error measurements are in [the numerical report](silam-encoding-benchmark.json); Chromium tile decode timings are in [the browser report](silam-encoding-browser.json).

![Grouped compressed tile sizes by region and layout](silam-encoding-sizes.svg)

| Layout | Region | Float32 | 2 sig. digits | Log16 + heat16 + left8 | Log16 + heat16 + left16 |
|---|---|---:|---:|---:|---:|
| forecast | regional | 3,268,792 | 3,262,680 | 1,313,096 | 2,083,676 |
| forecast | europe | 15,577,321 | 7,581,593 | 7,426,316 | 8,345,589 |
| history | regional | 1,812,571 | 1,812,991 | 728,531 | 1,160,870 |
| history | europe | 774,987 | 774,987 | 282,261 | 512,903 |

The mixed UInt8 pollen-left candidate was smallest in these winter files, but the savings vary substantially by region and taxon. Regional concentrations/heatsum are nearly constant winter fields and compress unusually well. In the Europe alder field, concentration maxima reached 78,848 grains/m³ and heatsum reached 531.26 deg_time. The log concentration candidate had 93 crossings of the benchmark thresholds (10, 100, 1,000, 15,000 grains/m³); two-significant-digit float had 480. That is a reason to require active-season threshold analysis and to avoid using compression alone to justify a switch. Heat16 maximum absolute error was about 0.0051 deg_time in these inputs; left8 maximum absolute error was about 0.00197. Bilinear stencil errors and per-variable quantiles are included in JSON.

## Recommendation and migration path

Keep Float32 gzip in production. Before considering a compact codec, rerun this benchmark on representative active-season runs from both domains and taxa, test threshold behavior and client interpolation across full seasons, and compare the seven-day Pages payload with like-for-like forecast horizons. If accepted, introduce a versioned encoding format and decoder alongside `silam-f32-gzip-v2`, publish a mixed-version fixture, verify old retained history remains readable, then switch writers only after compatibility checks. Keep the existing decoder until all seven-day history expires; only then remove the legacy path. The current projection rows in JSON are illustrative winter substitutions, not active-season capacity forecasts.

## Reproduction

`python scripts/benchmark_silam_encoding.py --run regional=... --run europe=... --report ... --markdown ... --fixtures ...` followed by `node scripts/benchmark_silam_decode.mjs FIXTURE_DIR OUTPUT.json`. The benchmark does not participate in the Pages build. CI runs the history and encoding unit checks.
