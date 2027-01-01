#!/usr/bin/env bash
# Called by static-silam.yml with a repository token that can write releases.
set -euo pipefail

tag=station-pollen-archive-v1
program=scripts/station_pollen.py
prefix=stations
marker=metadata.json
title='Pollenrapporten station observation archive'
notes='Daily observations from the Palynological Laboratory, Swedish Museum of Natural History. Repackaged by PollenMonitor under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/). Each asset is a complete snapshot of the retained observation years.'
keep_previous=6
refresh_args=()
deadline=()
if [[ ${2:-} == weather ]]; then
  tag=station-weather-archive-v1
  program=scripts/station_weather.py
  prefix=weather
  marker=weather-metadata.json
  title='Open-Meteo station weather archive'
  notes='Open-Meteo forecast and ERA5 weather data, repackaged by PollenMonitor under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Each asset contains all retained years and the independently retained first-day forecasts. Weather data are model estimates.'
  keep_previous=2
  refresh_args=(--stations "$3")
  deadline=(timeout 540)
elif [[ ${2:-} == onset ]]; then
  tag=station-onset-revisions-v1
  program=scripts/station_onset.py
  prefix=onset
  marker=onset-metadata.json
  title='Station M7 onset predictions and ERA5-Seamless input'
  notes='Complete revised station onset time series and verified training-compatible Open-Meteo weather. Issued forecasts are archived separately by month. See docs/station-onset.md.'
  keep_previous=2
  refresh_args=(--stations "$3" --weather "$4" --models "$5" --work "$6" --write-releases)
  deadline=(timeout 720)
elif [[ ${2:-} == pollen-model ]]; then
  tag=station-pollen-model-index-v1
  program=scripts/station_pollen_models.py
  prefix=index
  marker=pollen-models-metadata.json
  title='Station SILAM and CAMS display index'
  notes='Indexed first-day and latest station pollen forecasts. The original, immutable vintages are stored in monthly station-pollen-model releases.'
  keep_previous=2
  refresh_args=(--stations "$3" --inputs "$4" --write-releases)
  deadline=(timeout 540)
elif [[ -n ${STATION_YEAR:-} ]]; then
  refresh_args=(--year "$STATION_YEAR")
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
destination=$1
release_exists=true
assets=()
if ! gh api "repos/$GH_REPO/releases/tags/$tag" > "$work/release.json" 2> "$work/error"; then
  if grep -Fq 'HTTP 404' "$work/error"; then
    release_exists=false
  else
    cat "$work/error" >&2
    exit 1
  fi
else
  jq -r '.assets[] | select(.state == "uploaded") | .name' "$work/release.json" > "$work/names"
  mapfile -t assets < <(grep -E "^${prefix}-[0-9]{8}T[0-9]{6}Z-[0-9]+-[0-9]+[.]json[.]gz$" "$work/names" | sort -r)
fi

publish() {
  mv "$1" "$destination"
  echo "ready=true" >> "$GITHUB_OUTPUT"
}

archive="$work/archive.json.gz"
stage_weather() {
  if [[ ${2:-} == weather && -n ${WEATHER_ARCHIVE_PATH:-} ]]; then
    cp "$1" "$WEATHER_ARCHIVE_PATH"
  fi
}
# Allow transient GitHub release-asset failures to recover before falling back.
download_archive() {
  local asset=$1 delay
  for delay in 0 5 15 30; do
    if (( delay > 0 )); then
      echo "::warning::Retrying station archive download $asset in ${delay}s" >&2
      sleep "$delay"
    fi
    rm -f "$archive"
    if gh release download "$tag" --pattern "$asset" --output "$archive" --clobber; then
      return 0
    fi
  done
  rm -f "$archive"
  return 1
}
for asset in "${assets[@]}"; do
  rm -rf "$work/previous"
  if download_archive "$asset" &&
     python "$program" --archive "$archive" --site "$work/previous" --publish-only &&
     [[ -s "$work/previous/$marker" ]]; then
    stage_weather "$archive" "${2:-}"
    if [[ "$asset" != "${assets[0]}" ]]; then
      echo "::warning::Newest durable station snapshot could not be restored; serving $asset"
      publish "$work/previous"
      exit 0
    fi
    break
  fi
done
if (("${#assets[@]}" > 0)) && [[ ! -s "$work/previous/$marker" ]]; then
  echo "::error::Could not restore a durable station archive; refresh skipped"
  exit 1
fi

if "${deadline[@]}" python -u "$program" --archive "$archive" --site "$work/updated" "${refresh_args[@]}" &&
   [[ -s "$work/updated/$marker" ]]; then
  name="$prefix-$(date -u +%Y%m%dT%H%M%SZ)-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT.json.gz"
  mv "$archive" "$work/$name"
  if [[ "$release_exists" == true ]] ||
     gh release create "$tag" --target "$GITHUB_SHA" --latest=false \
       --title "$title" --notes "$notes"; then
    if gh release upload "$tag" "$work/$name"; then
      stage_weather "$work/$name" "${2:-}"
      publish "$work/updated"
      for asset in "${assets[@]:keep_previous}"; do
        gh release delete-asset "$tag" "$asset" --yes ||
          echo "::warning::Could not remove expired station snapshot $asset"
      done
      exit 0
    fi
  fi
  echo "::warning::Could not save an updated station archive to the release"
else
  echo "::warning::Station refresh failed; retaining archived observations"
fi
if [[ -s "$work/previous/$marker" ]]; then
  publish "$work/previous"
else
  echo "::warning::No previous station archive is available"
fi
