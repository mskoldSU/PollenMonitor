# Frontend-only Pages publication

## Workflows

`static-silam.yml` remains the daily/manual full-data workflow used by the Cloudflare scheduler, and its publishing build is restricted to `main`. It still owns SILAM downloads, phenology, station refreshes, archive writes, seven-day grid-history retention, and full Pages assembly. A push to a data, model, archive, schema, source-mask, static-data, or relevant workflow implementation path starts this workflow. A successfully validated operational model release and a manual backfill that adds new archived weather also dispatch it. Test-only, docs-only, and benchmark-only changes do not.

`frontend-pages.yml` starts on changes to the seven browser files listed by `scripts/pages_publish.py`, or by manual dispatch on `main`. It selects the newest completed `static-silam.yml` run on `main` whose `build` and `deploy` jobs both succeeded. It checks the workflow identity and `github-pages` artifact from that same run, downloads that exact artifact, safely unpacks it, and overlays only the allowlisted browser files from the latest `main` commit. The deploy step runs only after snapshot and size validation pass.

The selection uses the full workflow run and artifact IDs, not the newest generic workflow run. A failed archive job does not hide a Pages publication if both the full `build` and `deploy` jobs succeeded. A run whose build or deployment failed is skipped because it did not replace Pages. If the newest deployed full snapshot's artifact is missing or expired, publication fails without falling back to an older data snapshot.

The full build resolves the latest frontend commit compatible with its data snapshot after data assembly and applies it before upload. A frontend-only commit is safe to overlay. If a newer data/schema/source-mask commit is already on `main` but has not yet been published, the full workflow fails its pre-publication freshness check instead of deploying stale data. The queued current full refresh then publishes that commit and its frontend. The frontend-only workflow instead stops before the first newer data change and overlays the latest frontend before that boundary. This keeps intermediate publications compatible with their data.

Both workflows use the same `static-silam-pages` concurrency group with `queue: max` and no cancellation. GitHub allows up to 100 pending runs in this mode; when that queue is full, additional runs are canceled. The Cloudflare dispatcher remains pointed at `static-silam.yml`; its next scheduled dispatch/retry recovers a missed daily refresh. To recover manually, dispatch `static-silam.yml` on `main` (the existing `station_year` input remains available). To publish only UI changes, dispatch `frontend-pages.yml` on `main`. [GitHub documents the queue limit and replacement behavior here](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#concurrency).

A commit changing both frontend and data paths starts both workflows. The shared queue serializes them. If frontend publication runs first, the full refresh follows and publishes new data with current UI; if the full refresh runs first, frontend publication selects its resulting artifact. Runs are processed in queue order, and the compatibility check keeps intermediate publications aligned with their selected data snapshot. With more than 100 pending publications, automatic cancellation remains possible and requires the manual/daily recovery described above.

## Data preservation and provenance

`pages_publish.py` is the shared overlay and validation implementation. Its allowlist is:

- `index.html`
- `birch-viewer.js`
- `weather.js`
- `history.js`
- `stations.js`
- `station-charts.js`
- `station-forecast-charts.js`

Source masks and `data/**` are classified as data inputs, so they remain in the full refresh and are never overlaid by the frontend workflow. The overlay hashes `forecast/`, `history/`, `stations/`, `data/`, and both source masks before and after the copy and fails if any of those bytes change. It validates regional and European pollen/weather tile counts and sizes, both onset manifests, history payload sizes, permanent station metadata, provenance, and the 950,000,000-byte site guard before uploading.

`pages-provenance.json` records the full-data workflow run ID, source commit, assembly time and run URL separately from the frontend commit and overlay time. A frontend publication verifies the artifact's provenance matches the selected run and SHA before overlaying the current frontend revision.

The existing full `github-pages` artifact is reused as the source snapshot. It measured 773,228,929 bytes in the January 2 full run. The seven allowlisted browser files total 159,619 bytes, so a separate data-only artifact would still contain over 99.9% of the Pages payload and would duplicate storage on full refreshes. The workflow avoids creating one. A frontend-only publication must upload a complete Pages artifact for `deploy-pages`; that output artifact has a one-day retention, while the latest full-data source artifact keeps its existing seven-day retention.

The frontend workflow does not download model or station APIs, run R/phenology, modify station releases, or write archives. It uses GitHub's API only to identify the full workflow run and its artifact.

## Validation and timing

Offline regression tests cover exact workflow/run/artifact selection, expired or missing artifact failure, malformed/missing snapshot files, path traversal in the nested Pages tar, byte-for-byte data preservation, full-build provenance, mixed frontend/data changes, and workflow serialization. The frontend workflow also runs `test_station_charts.mjs` and `test_weather.mjs` against the latest `main` files.

Measured baseline from full workflow run [53273369496](https://github.com/mskoldSU/PollenMonitor/actions/runs/53273369496):

| Measurement | Result |
|---|---:|
| Full workflow start to completion | 17 min 58 sec |
| Full build job | 11 min 06 sec |
| `upload-pages-artifact` step | 23 sec |
| Full Pages artifact size | 773,228,929 bytes |

A local cross-run artifact download was attempted but the restricted workspace transferred 0 bytes and timed out after 470.4 seconds. It therefore does not measure GitHub-hosted runner transfer speed. The frontend workflow has not yet run on `main`; its actual end-to-end time and cross-run download duration must be recorded after this PR is merged. The designed saving is removal of the full workflow's 11-minute build and the parallel station refresh, at the cost of downloading, validating, and re-uploading the existing 773 MB site. This is the remaining acceptance measurement.

## Manual recovery

- Full data, model, archive, or schema refresh: dispatch `Build static SILAM forecast` on `main`.
- Frontend-only republish from the latest valid data snapshot: dispatch `Publish current frontend over latest SILAM snapshot` on `main`.
- If the snapshot selection or validation fails, Pages is left untouched. Run a full refresh to create a fresh eligible artifact, then retry the frontend workflow.
