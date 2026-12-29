#!/usr/bin/env bash
# Called by static-silam.yml with a repository token that can write releases.
set -euo pipefail

tag=station-pollen-archive-v1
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
  mapfile -t assets < <(awk '/^stations-[0-9]{8}T[0-9]{6}Z-[0-9]+-[0-9]+[.]json[.]gz$/' "$work/names" | sort -r)
fi

publish() {
  mv "$1" "$destination"
  echo "ready=true" >> "$GITHUB_OUTPUT"
}

archive="$work/archive.json.gz"
for asset in "${assets[@]}"; do
  rm -rf "$work/previous"
  if gh release download "$tag" --pattern "$asset" --output "$archive" --clobber &&
     python scripts/station_pollen.py --archive "$archive" --site "$work/previous" --publish-only; then
    if [[ "$asset" != "${assets[0]}" ]]; then
      echo "::warning::Newest durable station snapshot could not be restored; serving $asset"
      publish "$work/previous"
      exit 0
    fi
    break
  fi
done
if (("${#assets[@]}" > 0)) && [[ ! -s "$work/previous/metadata.json" ]]; then
  echo "::error::Could not restore a durable station archive; refresh skipped"
  exit 1
fi

year_args=()
if [[ -n ${STATION_YEAR:-} ]]; then
  year_args=(--year "$STATION_YEAR")
fi
if python -u scripts/station_pollen.py --archive "$archive" --site "$work/updated" "${year_args[@]}"; then
  name="stations-$(date -u +%Y%m%dT%H%M%SZ)-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT.json.gz"
  mv "$archive" "$work/$name"
  if [[ "$release_exists" == true ]] ||
     gh release create "$tag" --target "$GITHUB_SHA" --latest=false \
       --title 'Pollenrapporten station observation archive' \
       --notes 'Daily observations from the Palynological Laboratory, Swedish Museum of Natural History. Repackaged by PollenMonitor under CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/). Each asset is a complete snapshot of the retained observation years.'; then
    if gh release upload "$tag" "$work/$name"; then
      publish "$work/updated"
      # Keep the new snapshot and the six newest previous snapshots.
      for asset in "${assets[@]:6}"; do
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
if [[ -s "$work/previous/metadata.json" ]]; then
  publish "$work/previous"
else
  echo "::warning::No previous station archive is available"
fi
