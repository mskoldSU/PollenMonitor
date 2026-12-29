# Station SILAM and CAMS pollen forecasts

The Stations pollen plot overlays hourly concentrations in grains/m³ on the measured daily bars. Pollenrapporten thresholds apply to observations only. The SILAM and CAMS controls can hide either model. By default, SILAM North takes precedence for each available hour, with separate colouring for the European extension. **Show SILAM overlap** displays both native runs. The plot marks archived and current forecast hours separately and shows the valid time and provider issue or retrieval time on hover.

## Sources and mapping

SILAM sampling reuses both NetCDF files already downloaded for the map. The native files expose hourly means at 12.5 m, an explicit model initialization and an hourly endpoint axis from lead 1. Station sampling uses the map's rotated-grid transform and unrounded bilinear interpolation at the exact requested coordinates. Points outside the outer cell centres are unavailable. A missing contributing corner makes the sample unavailable. The map exports and their retention are independent of these station records. [FMI SILAM pollen forecasts](https://silam.fmi.fi/pollen.html) · [THREDDS source](https://thredds.silam.fmi.fi/thredds/catalog/catalog.html)

CAMS uses `domains=cams_europe` and `forecast_days=7` on the Open-Meteo Air Quality API, in UTC, with up to five locations per request. The API accepts a seven-day axis but documents approximately four days of European pollen data. Each successful location keeps its returned grid coordinates and retrieval time. The actual CAMS initialization is unavailable. The vintage retains the response axis and all values and nulls, including earlier hours in that response, while the display only treats hours at or after retrieval as verifiably forecast. The browser never queries providers directly. [Air Quality API](https://open-meteo.com/en/docs/air-quality-api) · [CAMS European ensemble data](https://ads.atmosphere.copernicus.eu/datasets/cams-europe-air-quality-forecasts)

The code uses fixed Pollenrapporten UUIDs from the API catalog. The provider names below describe the comparable pollen groups, without implying species-level resolution of observations. Mugwort uses the native aggregate variable only. Olive is retained in both archives and has no corresponding observation selector. CAMS Europe lists hazel at its own data store, but the Open-Meteo route used here does not expose it.

| Pollenrapporten | SILAM field suffix | CAMS field |
| --- | --- | --- |
| Al | ALDER_m22 | alder_pollen |
| Björk | BIRCH_m22 | birch_pollen |
| Hassel | HAZEL_m23 | — |
| Gräs | GRASS_m32 | grass_pollen |
| Gråbo | MUGWORT_m18 | mugwort_pollen |
| Malörtsambrosia | RAGWEED_m18 | ragweed_pollen |
| Olive, archive only | OLIVE_m20 | olive_pollen |

Credit for SILAM goes to the Finnish Meteorological Institute. The pollen site describes its products as intended for scientific use. Credit for CAMS goes to the Copernicus Atmosphere Monitoring Service European ensemble and Open-Meteo. The CAMS data store specifies CC BY. The public Open-Meteo endpoint is intended for noncommercial use and publishes limits of 600 weighted calls per minute and 10,000 per day. [FMI pollen product terms](https://silam.fmi.fi/pollen.html) · [CAMS attribution](https://open-meteo.com/en/docs/air-quality-api#citation) · [Open-Meteo limits](https://open-meteo.com/en/pricing)

## Vintage policy and storage

Monthly releases `station-pollen-model-YYYY-MM` append compressed immutable station vintages with hours, full numeric precision, native fields, source, requested coordinates, model coordinates or interpolation stencil, and timestamps. SILAM assets deduplicate the same initialization and identical native sampled contents. A changed native vintage under the same initialization is retained separately. CAMS uses retrieval time in its identity because the actual issue time cannot be verified. No retrospective analysis is used to fill the archive. Failed sources leave their prior vintages in place and cannot produce a new valid timestamp.

The compact Pages index uses the most recent eligible issue for future hours, and the earliest eligible issue within 24 hours of valid time once the hour has passed. An hour with no eligible candidate remains unavailable. A missing native value does not erase another verified candidate. The original archived vintages retain both grids and their full overlap. The derived `station-pollen-model-index-v1` release retains three complete index snapshots. Historical vintages themselves are retained in the monthly releases. Large historical displays remain subject to the 950 MB limit.

**Model daily means** render only when every expected local hour is available from the same source. SILAM's hourly means end at the reporting time, so intervals include the value ending at the next midnight. CAMS uses reported hourly valid times. DST days require 23 or 25 hours. Where the display policy selects different vintages within a complete day, the tooltip identifies a mixed-vintage average. The combined SILAM display keeps the two grids separate, so a handover day may have no daily marker for either grid. Switch on the overlap to see the individual native means when complete.

## Verification

- The December 28, 2026 00 UTC SILAM inputs covered 23 stations, seven fields and the expected 48 and 120 hours. Regional data ended December 30 at 00:00 UTC and Europe ended January 2 at 00:00 UTC. For the 23 stations, the independent PROJ rotated coordinates agreed within 5.2e-14 degrees. Independent SciPy interpolation agreed for 138 winter station/field checks. Nonzero synthetic interiors and edges also matched to 1e-12. FMI NCSS at Stockholm independently returned zero birch at December 28 12:00 UTC on both grids, matching the sample.
- The December 29 CAMS request returned all six documented fields at all 23 sites, with 97 finite hours per field through January 2 00:00 UTC. The remaining 71 hours on the requested axis were null. The two-station Stockholm and Kiruna endpoint probe agreed on units and coverage. Winter zeros are kept as numeric zeros. No CAMS hazel values or inferred run timestamps were added.
- The winter compressed SILAM vintages totalled 4.55 kB for the two grids, and the 23-location CAMS response was 2.68 kB. The compressed initial display index was 53.45 kB and its Pages files were 0.39 MB. The full schedule can return around 50,000 station-taxon slots a day, including unavailable fields, or 18.3 million a year. At roughly 8–24 JSON bytes per slot, allow 146–440 MB/year before compression plus metadata. The monthly immutable layout separates this growth from the Pages index.
- Offline tests cover duplicate and distinct vintages, CAMS batch failures, first-day and latest selection, zero and null, and complete days on either DST transition. Chromium checked source visibility, daily means, year crossover, shared dates, unavailable models, and the existing SILAM map and weather. The forecast overlay screenshot uses nonzero synthetic hourly series and real archived Stockholm birch measurements to demonstrate presentation. It is not a forecast verification plot.

![Station pollen comparison using a labelled synthetic forecast fixture](images/station-model-pollen-fixture.png)

The Observed pollen view now includes [taxon-specific onset and native SILAM phenology](station-phenology.md).
