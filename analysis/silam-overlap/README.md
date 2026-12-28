# Why the SILAM weather forecast jumps at the handover

**Finding.** At 61.8950° N, 13.6630° E, almost the entire 6.31°C drop comes from a difference between the forecasts that is already present before the switch. Independent interpolation and direct SILAM queries reproduce it. Keep the two sources visible and the operational onset inputs unchanged while testing alternatives.

[Methods and reproduction](Methods.md) · [Pooled results](summary.csv) · [All ten gridded layers](maps.nc) · [Hourly site data](series.csv)

## The reported point

The forecast **initialized 28 December 2026 at 00 UTC** switches from Northern Europe to Europe on **30 December at 01 UTC**. The requested location maps to 61.90588° N, 13.65719° E. At midnight Europe was already 5.99°C colder. It cooled just 0.32°C in the next hour.

| Variable | Regional +48 | Europe +48 | Europe +49 | Actual switch, +49 minus regional +48 |
|---|---:|---:|---:|---:|
| Temperature (°C) | −4.86 | −10.85 | −11.17 | −6.31 |
| Relative humidity (%) | 74.10 | 91.42 | 92.09 | +17.99 pp |
| VPD (kPa) | 0.110 | 0.023 | 0.021 | −0.090 |
| Precipitation (mm/h) | 0 | 0 | 0 | 0 |
| Wind speed (m/s) | 3.33 | 2.31 | 2.30 | −1.02 |

These are [source values](example_switch.csv) before display rounding. The viewer shows about −4.9 to −11.2°C. Across all 600,000 cells the independent PROJ transform agrees with the operational transform to within 10⁻¹² degrees. An independent interpolation check at four leads agreed within 2 × 10⁻¹¹ in the displayed units. At the example cell, [direct NCSS checks](verification.csv) agree within 0.00002°C. The [four weights](corners.csv) put about 61% on the northeastern European neighbour. Viewer quantization contributes under 0.05°C here.

![Paired hourly forecasts for the reported point across the four runs](figures/example.png)

## How widespread is the disagreement?

Differences below are **Europe minus Northern Europe**. Each comparison matches the run and valid hour. The four 00 UTC starts on 25–28 December yield 115.2 million paired cell-hours per variable, including sea. They cover five distinct days with repeated valid times. RMSE here measures disagreement between forecasts. Neither forecast is an observation.

| Hourly variable | Mean | RMSE | RMS step at switch | Maps of mean and RMSE |
|---|---:|---:|---:|---|
| Temperature (°C) | +0.003 | 1.193 | 1.457 | [Pooled](figures/temperature.png) · [28 Dec](figures/temperature-28.png) |
| Relative humidity (pp) | −0.258 | 5.054 | 5.502 | [Pooled](figures/humidity.png) · [28 Dec](figures/humidity-28.png) |
| VPD (kPa) | +0.0027 | 0.0416 | 0.0449 | [Pooled](figures/vpd.png) · [28 Dec](figures/vpd-28.png) |
| Precipitation (mm/h) | −0.005 | 0.311 | 0.350 | [Pooled](figures/precipitation.png) · [28 Dec](figures/precipitation-28.png) |
| Wind speed (m/s) | −0.257 | 1.712 | 1.805 | [Pooled](figures/wind.png) · [28 Dec](figures/wind-28.png) |

![European minus regional temperature and RMS difference](figures/temperature.png)

**Terrain and coast.** The near-zero temperature difference averaged over the domain hides opposite signs. Inland, Europe averaged 0.34°C warmer below 200 m and 1.23°C colder at ≥600 m. Temperature RMSE rose from 0.81°C in low-relief inland cells to 2.67°C in rugged ones. Wind RMSE rose from 1.00 to 3.60 m/s. Over water within 10 km of land, temperature RMSE was 1.36°C, versus 0.58°C beyond 25 km. The example is inland at approximately 758 m in the reference terrain. Different grid representations of slopes, exposure and shorelines are plausible contributors. Actual model terrain and surface masks are unavailable, so these [associations](terrain.csv) cannot identify the cause. Even after [averaging both fields over 25 km squares](block_means.csv), temperature RMSE was 1.09°C.

**Persistence.** At the reported point, Europe's 48-hour mean temperature difference progressed from −0.57 to −1.39, −2.07 and −2.81°C. Across the domain, [spatial correlations between day 1 and day 2 difference maps](stability.csv) averaged 0.81 for wind, 0.68 for temperature, 0.54 for RH, 0.55 for VPD and 0.24 for precipitation. Differences were more repeatable for the same valid day in consecutive forecasts. This suggests both location and weather matter.

**Time of day.** At 12 UTC Europe averaged 0.08°C warmer and 0.80 pp less humid, versus 0.06°C colder and 0.11 pp more humid at 00 UTC. [Domain profiles](figures/diurnal.png) summarize these contrasts. Local hourly patterns were poorly repeatable after removing local means (first versus last run correlations all below 0.10 in magnitude). All runs start at midnight, confounding lead and clock hour. [Shifting Europe by ±1 or ±2 hours](shifts.csv) gave no consistent improvement across variables.

[Paired series for the reported point, Stockholm and Helsinki](figures/locations.png) · [Three extreme locations](figures/extremes.png) · [Site statistics](sites.csv). The largest December 28 temperature RMSE was 8.82°C at 61.187° N, 7.560° E. Peaks in wind and precipitation RMSE were 14.89 m/s and 4.51 mm/h in two nearby western Norwegian cells.

## What to do at the switch

**For the viewer, show the overlapping traces or break the line at the switch.** This makes the disagreement visible without suggesting a sudden physical change. Keep the unadjusted series available. A fading local adjustment merits a separate trial for continuity.

The [experiment](methods.csv) compares Europe at +49…72 with the next regional run at +25…48 for the same valid hours. Only three forecast pairs are available. The next regional forecast is a consistency reference with newer information, so lower RMSE does not establish better accuracy.

| Method | Temperature switch RMS (°C) | Next-day temperature RMSE (°C) | Next-day wind RMSE (m/s) | Next-day precipitation RMSE (mm/h) |
|---|---:|---:|---:|---:|
| Unchanged | 1.46 | 1.65 | 2.47 | 0.408 |
| Apply previous 24 h mean local offset | 0.96 | 1.46 | 2.28 | 0.409 |
| Fade last hourly offset to zero over 12 h | 0.30 | 1.52 | 2.37 | 0.413 |
| Blend toward Europe over final 12 regional hours | 0.27 | 1.65 | 2.47 | 0.408 |

A 24-hour local correction improved temperature agreement on all three pairs. Fading the final offset reduced the visible step more and slightly improved next-day RH and VPD agreement. Blending changes the final regional hours and leaves the extension itself unchanged. Avoid additive precipitation correction. It can introduce spurious wet hours and showed little benefit. If adjusting temperature and RH, bound RH and recompute VPD.

**Keep onset covariates separate.** Across overlapping days, RMSE was 0.99°C for mean temperature, 2.68 mm for precipitation total, 1.46 m/s for mean wind and 0.0476 kPa for maximum VPD. Interpolating hourly fields before taking maximum VPD instead of following the operational daily order contributed only 0.0023 kPa RMS difference between the two European calculations. Applying the full offset would change day-three mean temperature by 1.07°C RMS and flip the 0–5°C chill indicator on 11.8% of land cells on average. Fading changes 2.6%, and blending changes 4.4% on day two. These [input sensitivities](thresholds.csv) can propagate through birch chilling, degree days and rolling precipitation and wind, and through hazel degree days and VPD. No onset probabilities were recalculated.

Before changing either model, compare several seasons of archived forecasts against independent stations and withheld regional runs, stratified by terrain, coast and lead. Then replay the daily predictors and assess onset calibration and timing. **No operational code or forecasts were changed.**
