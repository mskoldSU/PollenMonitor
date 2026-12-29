# Station pollen and SILAM phenology

The Stations **Observed pollen** view shows observed and forecast concentrations, then cumulative P(onset), SILAM heat sum, and SILAM pollen left. All four use the same station, pollen taxon, dates and horizontal plot limits. Weather keeps its own tab and uses the same date controls. The date reset still uses the available Open-Meteo horizon. Shorter SILAM runs leave blank space to the right.

The station onset panel selects Birch M7 or Hazel M7 by the Pollenrapporten UUID. Other taxa have no onset plot. Each curve retains the existing seasonal reset, historical and forecast distinction, true zero before risk, and missing values. Birch validation is limited to Sweden. Hazel's risk window is provisional. The model and fit are the same as in the [station onset documentation](station-onset.md).

## Native SILAM fields and source support

The station extractor reads the same downloaded Northern Europe and Europe files used for the map. The verified native `heatsum_POLLEN_*` and `poll_left_POLLEN_*` variables use `(time, rlat, rlon)`, with no vertical axis. They report one-hour means at the same timestamps as the concentration series. Heat sum uses SILAM's native `deg_time`. Pollen left is a fraction; the browser multiplies it by 100 and fixes the displayed axis to 0–100%. The archive retains the unrounded interpolated values, native units, field names, issue and valid times, and interpolation geometry. See the [FMI forecast description](https://silam.fmi.fi/pollen.html) and the [pollen model documentation](station-pollen-models.md).

All positive-weight corners must contain valid numeric values for interpolation. The raw series preserve masked values as null and save numeric zeros. The separate support flag restricts the display to stations whose contributing corners have shown positive pollen left in that native run or in the matching map source mask. A zero remains a valid reading at a supported site. A run with zeros throughout and no other positive source evidence is ambiguous, so the display leaves it blank. This follows the map's inferred source proxy, which uses positive pollen-left as source evidence. Native `poll_tot_m2` was positive over the entire Northern Europe grid for several taxa even where pollen left was zero, and it was absent for the aggregate mugwort field.

| Taxon | Heat sum | Pollen left | Supported stations, North / Europe |
| --- | --- | --- | --- |
| Alder | Yes | Yes | 22 / 22 |
| Birch | Yes | Yes | 23 / 23 |
| Hazel | Yes | Yes | 21 / 20 |
| Grass | — | Yes | 22 / 23 |
| Mugwort (aggregate) | — | Yes | 21 / 22 |
| Ragweed | Yes | Yes | 11 / 15 |
| Olive, archive only | Yes | Yes | 22 / 23 |

Coverage is from the December 28, 2026 00:00 UTC run sampled at all 23 stations. The archived time axes contained 48 and 120 hours respectively. CAMS supplies the concentration overlay and has no corresponding phenology in this viewer.

## Display and archives

Northern Europe has priority at each overlapping hour. If its final native hour and the European overlap both have samples, the continuation transfers European heat increments from that hour. For pollen left it multiplies the last regional fraction by the European fraction divided by the European starting fraction, bounded by the starting regional stock. When Europe starts at zero and shows no further depletion, the regional value is held. An anchored line stops at a missing hour, a change in European vintage, a calendar-year boundary, or a decrease in native European heat sum or increase in native European stock. Subsequent Europe values are shown as native where available. This avoids applying an offset across gaps or a reset. The plotted handover has a purple marker. **Show SILAM overlap** displays the unadjusted native curves side by side.

The monthly immutable station pollen model releases now contain optional phenology fields and source-support flags. Earlier concentration-only assets and Pages files still load. The display index applies the same first-day rule for past hours and the latest eligible run for future hours, separately for each native grid and field. Raw overlapping values are retained permanently. Adding fields to a previously collected initialization produces a distinct archive asset; identical enriched data deduplicate. Historical phenology is unavailable for concentration-only runs unless the exact native file is recoverable and sampled.

## Verification

- Direct FMI subset requests at Stockholm on both grids returned 0 `deg_time` and 1.0 birch pollen-left fraction at December 29 12:00 UTC, matching the samples. Across 828 field/station/hour comparisons per grid, independent PROJ and SciPy matched within 2.3e-12 using the map's uniform grid coordinates. Interpolating directly on the original float grid coordinates changed the samples by at most 2.53e-5. Tests verify a missing contributing cell, an out-of-range value, and a valid zero.
- The two enriched native station bundles totalled 9.39 kB compressed in this winter example, compared with about 4.55 kB for concentration alone. The generated static pollen-model files totalled 0.92 MB in a preview that also included the previous concentration-only production vintages. The existing final Pages size limit still applies.
- Offline tests cover old and enriched vintages, explicit M7 taxon mapping, units, shared axis limits, New Year, and anchoring with overlap, missing values and resets. Chromium checks use the saved native samples and staged station weather/onset records, including delayed requests, missing onset data, the existing map and a mobile viewport. The production Pages build will run after merge.

![Stockholm’s concentration, onset, heat sum and remaining pollen with the same date axis](images/station-integrated-phenology.png)
