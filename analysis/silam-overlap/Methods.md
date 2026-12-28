# Data and methods

[Report](README.md) · [Input inventory](inputs.csv) · [Gridded statistics](maps.nc)

## Forecast pairing

The inputs are FMI SILAM pollen v6.1 [Northern Europe](https://thredds.silam.fmi.fi/thredds/catalog/silam_regional_pollen_v6_1/files/catalog.html) and [Europe](https://thredds.silam.fmi.fi/thredds/catalog/silam_europe_pollen_v6_1/files/catalog.html) physical files for 25–28 December 2026. Each run starts at 00 UTC. We check the reference date, units and time axes, and match by initialization and valid time. Both models report hourly time means. Leads +1 through +48 overlap. The regional grid has 750 × 800 cells at 0.0225° rotated spacing, Europe 549 × 459 at 0.1°. No missing values were encountered in the fields used. Analysis uses unpacked source values, stored at float32 precision after regridding.

Every pair of one cell and one forecast hour gets equal weight, including sea. Four starts yield 192 forecast hours per cell and 120 distinct valid hours. Repeated valid hours have different leads. Neighboring cells, times and runs are dependent. Treat results as descriptive for this weather episode.

Temperature is 2 m kelvin minus 273.15. Humidity is 2 m fractional RH clipped to [0,1] and multiplied by 100. Precipitation is mean water-equivalent flux in kg m⁻² s⁻¹ times 3600. Wind is scalar 10 m speed. Interpolate these four fields before calculating VPD as 0.6108 exp(17.27 T / (T + 237.3)) (1 − RH / 100) kPa with T in °C. Humidity differences are percentage points (pp).

## Independent registration checks

[prepare.py](prepare.py) builds both rotated CRSs directly from the NetCDF CF attributes via PROJ. It transforms every regional centre to geographic longitude and latitude, then to European rotated coordinates. Fractional indices come from the stored European axes. SciPy samples with first-order interpolation and a NaN boundary guard. All centres lie inside. The operational [spherical transform](../../scripts/backfill_temperature.py) and RegularGridInterpolator are used only as comparators. [Validation log](projection.txt) records maximum discrepancies across all cells, in variable order temperature, RH, precipitation, wind. All coordinate comparisons cover the full grid. Field comparisons use leads 1, 24, 48 and 49 on 28 December.

[verify.py](verify.py) independently queries the physical-file NCSS service for the reported point and four European centres, keyed by timestamp. [corners.csv](corners.csv) gives indices, coordinates and weights. [viewer-check.mjs](viewer-check.mjs) executes the actual map projection and weather decoder from commit [9a03809](https://github.com/mskoldSU/PollenMonitor/tree/9a03809) on the December 28 snapshot. The viewer reconstructs regular axes from the endpoints. Small weight differences reflect float32 axis spacing. [verification.csv](verification.csv) gives maximum absolute disagreement against the independent calculation over 48 regional and 72 European hours. Viewer differences include integer rounding. The point comparison includes the unshown European overlap.

## Reading the results

- [Per run](overlap.csv), [per lead](by_lead.csv) and [by UTC hour](diurnal.csv) give signed Europe minus Northern Europe means and root mean square differences. MAE averages absolute differences. RMSE squares each difference before averaging and taking the square root. Maps use the same operations through time at each cell. The packed [NetCDF](maps.nc) includes both axes, the rotated pole and all ten pooled layers. Colour clipping affects figures only.
- [Stability](stability.csv) uses Pearson correlations across cells of daily signed difference maps. The three comparisons are days 1 and 2 within a run, day 1 of successive runs, and day 2 against the next run's day 1 at the same valid times. Correlations are averaged over pairs. The bias energy fraction is mean squared cell bias divided by overall mean squared difference. The hourly range uses the maximum minus minimum of each cell's 24 UTC-hour means. The clock correlation compares the first and last runs' 24-hour profiles after subtracting their respective cell means, pooling hours and cells.
- [Spatial support](block_means.csv) averages both fields over identical non-overlapping square blocks before differencing. Rough and flat groups use block-centre relief ≥100 m and <25 m. [Timing](shifts.csv) compares regional hours 3–46 with European leads offset by −2 to +2 hours. [Precipitation events](precip_events.csv) reports fractions of cell-hours meeting or exceeding each intensity threshold.
- [Geographic groups](terrain.csv) use [Natural Earth 1:10m land](https://www.naturalearthdata.com/downloads/10m-physical-vectors/10m-land/) rasterized at 0.01° and sampled on the regional grid with a 20-cell margin. Coast proximity is approximate distance to the nearest opposite land/sea cell at 2.502 km per grid step. Coastal means ≤10 km, inland or offshore >25 km. Small islands and fjords can be misclassified. This measures marine proximity, not lake shores.
- [WorldClim 2.1 elevation](https://www.worldclim.org/data/worldclim21.html) at 2.5 arc minutes supplies the containing pixel for each land centre. Relief is local elevation SD with Gaussian weights (σ ≈ 5 km), excluding missing and ocean pixels. Ridges and valleys are >25 km inland with elevation more than 100 m above or below the local weighted mean. Elevation groups use <200, 200 to <600 and ≥600 m. The classes overlap across comparisons. External terrain is a proxy. The SILAM files do not supply both models' actual surface elevations or masks.
- [Sites](sites.csv) and [hourly values](series.csv) include three selected locations and separate maxima of December 28 cell RMSE for temperature, precipitation and wind. Extremes are deliberately selected. Leads 49–72 show Europe only. Site coordinates refer to regional centres.

## Transition experiments

[Transition](transition.csv) separates Europe(+48) minus regional(+48) and Europe(+49) minus Europe(+48), which add to the switch step. [Extension](extension.csv) and [thresholds](thresholds.csv) contain counterfactuals for every run. Each uses only the current run to construct the candidate. The same 600,000 cells are compared throughout.

| Method | Rule |
|---|---|
| raw | Regional through +48, Europe from +49 |
| offset24 | Add the mean regional minus European difference from +25…48 throughout +49…72 |
| fade1, fade6 | Add the last one-hour or six-hour mean difference multiplied by max(0, 1 − h/12) at h hours after +48 |
| blend12 | At +37…48 raise European weight from 1/12 to 1 in steps of 1/12. Leave later hours alone |

Corrections apply to each primitive separately, with physical bounds on RH, wind and precipitation, then VPD is recomputed. Applying additive corrections to precipitation is a sensitivity test. It can create precipitation during otherwise dry hours.

Step RMSE and the 95th percentile of absolute steps refer to +48 → +49. Window peak is the 95th percentile across cells of their largest absolute hourly step between +36 and +60. For 25–27 December, compare +49…72 against the next regional run's +25…48 for the same valid times. The next run has newer information and its own errors. This tests consistency with a later regional forecast only. Blank scores mean no next run or identical post-switch values for blend12 and raw. Pooled RMSE is the square root of the mean of equally weighted squared run RMSEs.

[Daily](daily.csv) follows the operational [onset input calculation](../../scripts/merge_weather_forecast.py). Daily periods end at +24, +48 and +72. Temperature and speed use means, precipitation uses the sum of hourly intensities times one hour (mm), VPD uses the maximum (kPa). Europe aggregates **before** interpolation. Order RMSE measures the difference from aggregating the hourly interpolant. The alternative daily change compares aggregates of adjusted hourly series with operational inputs on day 2 for blend12 or day 3 for corrections. This includes any VPD aggregation-order effect. The threshold table gives land fractions changing 0–5°C chill membership and land mean absolute changes in positive degree days above 0 and 3.5°C. These are input sensitivities, with no seasonal risk mask or hazard refit.

## Reproduction

Run from the repository root at the analysis revision. Allow about 20 GB temporary disk. Python 3.14 was used with numpy 2.5.5, scipy 1.18.1, netCDF4 1.7.6, pyproj 3.8.0, matplotlib 3.11.2, pyshp 3.2.0 and rasterio 1.5.2. The source catalog rotates. If URLs have expired, restore the exact files listed in [inputs.csv](inputs.csv) to the local .overlap-cache folder before running. The gridded summaries, paired series and tables remain readable without the original downloads.

```bash
A=analysis/silam-overlap
python "$A/inputs.py"
for d in 28 27 26 25; do python "$A/prepare.py" "$d"; done > "$A/projection.txt"
for task in geography metrics extension diagnostics figures pool; do python "$A/$task.py"; done
```

The optional point verification needs the December 28 Pages artifact from [build 52314778018](https://github.com/mskoldSU/PollenMonitor/actions/runs/52314778018) or an equivalent local build using those two files, plus the NCSS endpoints while available. Set SITE to the directory containing forecast. Run the viewer check with the JS source from commit 9a03809.

```bash
SITE=/path/to/site node "$A/viewer-check.mjs" > .overlap-cache/js.json
python "$A/verify.py"
```
