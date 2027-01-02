"""Validate and assemble data-preserving GitHub Pages publications."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile


FRONTEND_FILES = (
    "index.html",
    "birch-viewer.js",
    "weather.js",
    "history.js",
    "point-series.js",
    "stations.js",
    "station-charts.js",
    "station-forecast-charts.js",
)
FRONTEND_SET = set(FRONTEND_FILES)
DATA_PATHS = ("data/", "source-mask.json", "source-mask-europe.json")
FULL_WORKFLOWS = {
    ".github/workflows/static-silam.yml",
    ".github/workflows/frontend-pages.yml",
    ".github/workflows/build-europe-mask.yml",
    ".github/workflows/backfill-temperature.yml",
    ".github/workflows/validate-birch-model.yml",
    ".github/workflows/validate-corylus-model.yml",
}
FULL_SCRIPTS = {
    "scripts/pages_publish.py",
    "scripts/pages_size_report.py",
    "scripts/build_source_mask.py",
    "scripts/backfill_temperature.py",
    "scripts/export_silam.py",
    "scripts/daily_silam.py",
    "scripts/export_birch.py",
    "scripts/point_history.py",
    "scripts/hourly_weather.py",
    "scripts/merge_weather_forecast.py",
    "scripts/station_onset.py",
    "scripts/predict_birch.R",
    "scripts/station_pollen.py",
    "scripts/station_weather.py",
    "scripts/station_pollen_models.py",
    "scripts/predict_station_onset.R",
    "scripts/refresh_station_release.sh",
    "scripts/fetch_onset_history.py",
}
NON_PUBLISH_PREFIXES = ("docs/", "analysis/")
NON_PUBLISH_PATHS = {
    "cloudflare-worker.js",
    "scripts/probe_live_silam.mjs",
    ".github/workflows/benchmark-silam.yml",
    ".github/workflows/predict-birch.yml",
    ".github/workflows/probe-backfill.yml",
    ".github/workflows/test-static-viewer.yml",
    ".github/workflows/test-daily-silam-maps.yml",
}
MAX_PAGES_BYTES = 950_000_000
PROVENANCE_NAME = "pages-provenance.json"
TAXA = ("ALDER_m22", "BIRCH_m22", "HAZEL_m23")


class SnapshotError(RuntimeError):
    pass


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def classify_changes(paths):
    """Return whether a push needs the full-data workflow and/or the UI overlay."""
    full = False
    frontend = False
    for path in paths:
        path = str(path).removeprefix("./")
        frontend |= path in FRONTEND_SET
        full |= path in FULL_WORKFLOWS or path in FULL_SCRIPTS
        full |= any(path.startswith(prefix) for prefix in DATA_PATHS)
        known_test = path.startswith("scripts/test_") or path.startswith("scripts/benchmark_")
        known_docs = (path in NON_PUBLISH_PATHS
                      or any(path.startswith(prefix) for prefix in NON_PUBLISH_PREFIXES)
                      or path.endswith(".md"))
        if path not in FRONTEND_SET and not full and not known_test and not known_docs:
            full = True
    return {"full": full, "frontend": frontend}


def compatible_frontend_revision(repo: Path, data_sha: str, main_sha: str) -> str:
    """Stop before the first later full-data change, keeping frontend/data compatible."""
    for sha in (data_sha, main_sha):
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise SnapshotError(f"Invalid Git revision {sha!r}")

    def git(*args, check=True):
        result = subprocess.run(["git", "-C", str(repo), *args], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if check and result.returncode:
            raise SnapshotError(f"Cannot resolve compatible frontend revision: {result.stderr.strip()}")
        return result

    ancestry = git("merge-base", "--is-ancestor", data_sha, main_sha, check=False)
    if ancestry.returncode:
        raise SnapshotError("Selected full-data commit is not an ancestor of current main")
    revisions = git("rev-list", "--first-parent", "--reverse", f"{data_sha}..{main_sha}").stdout.split()
    compatible = data_sha
    for revision in revisions:
        parent = git("rev-parse", f"{revision}^1").stdout.strip()
        changed = git("diff", "--name-only", parent, revision).stdout.splitlines()
        if classify_changes(changed)["full"]:
            break
        compatible = revision
    return compatible


def assert_data_current(repo: Path, data_sha: str, main_sha: str):
    """Reject a stale full build that would publish data behind a newer main change."""
    compatible = compatible_frontend_revision(repo, data_sha, main_sha)
    if compatible != main_sha:
        raise SnapshotError("A newer data, schema, source-mask, or workflow change is on main; skip this stale full run")


def assert_data_current(repo: Path, data_sha: str, main_sha: str):
    """Reject a stale full build that would publish data behind a newer main change."""
    compatible = compatible_frontend_revision(repo, data_sha, main_sha)
    if compatible != main_sha:
        raise SnapshotError("A newer data, schema, source-mask, or workflow change is on main; skip this stale full run")


def select_snapshot(runs, artifacts_by_run, workflow_id, jobs_by_run):
    """Select the newest successful main run of the exact full-refresh workflow.

    A missing/expired artifact on that run is an error. Falling back to an older
    successful publication could silently roll data back.
    """
    candidates = [run for run in runs
                  if str(run.get("workflow_id")) == str(workflow_id)
                  and run.get("head_branch") == "main"
                  and run.get("status") == "completed"]
    candidates.sort(key=lambda run: (run.get("created_at", ""), int(run.get("id", 0))),
                    reverse=True)
    run = next((candidate for candidate in candidates
                if {job.get("name"): job.get("conclusion")
                    for job in jobs_by_run.get(str(candidate["id"]), [])}.get("build") == "success"
                and {job.get("name"): job.get("conclusion")
                     for job in jobs_by_run.get(str(candidate["id"]), [])}.get("deploy") == "success"), None)
    if run is None:
        raise SnapshotError("No main static-silam.yml run has successful build and Pages deployment jobs")
    artifacts = artifacts_by_run.get(str(run["id"]), [])
    artifact = next((item for item in artifacts if item.get("name") == "github-pages"), None)
    if not artifact:
        raise SnapshotError(f"Latest successful full run {run['id']} has no github-pages artifact")
    if artifact.get("expired"):
        raise SnapshotError(f"Latest successful full run {run['id']} github-pages artifact expired")
    if int(artifact.get("size_in_bytes", 0)) <= 0:
        raise SnapshotError(f"Latest successful full run {run['id']} has an empty github-pages artifact")
    sha = run.get("head_sha", "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise SnapshotError(f"Latest successful full run {run['id']} has an invalid commit SHA")
    return {"run_id": str(run["id"]), "sha": sha,
            "created_at": run.get("created_at", ""),
            "url": run.get("html_url", ""),
            "artifact_size": int(artifact["size_in_bytes"])}


def select_from_github(repo):
    def api(path):
        result = subprocess.run(["gh", "api", path], check=True, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return json.loads(result.stdout)

    root = f"repos/{repo}/actions"
    workflow = api(f"{root}/workflows/static-silam.yml")
    workflow_id = workflow["id"]
    runs = api(f"{root}/workflows/{workflow_id}/runs?branch=main&status=completed&per_page=100")
    eligible = [r for r in runs.get("workflow_runs", [])
                if r.get("head_branch") == "main" and r.get("status") == "completed"]
    eligible.sort(key=lambda r: (r.get("created_at", ""), int(r.get("id", 0))), reverse=True)
    if not eligible:
        raise SnapshotError("No completed main publication exists for static-silam.yml")
    jobs = {}
    selected_run = None
    for candidate in eligible:
        response = api(f"{root}/runs/{candidate['id']}/jobs?per_page=100")
        jobs[str(candidate["id"])] = response.get("jobs", [])
        by_name = {job.get("name"): job.get("conclusion") for job in jobs[str(candidate["id"])]}
        if by_name.get("build") == "success" and by_name.get("deploy") == "success":
            selected_run = candidate
            break
    if selected_run is None:
        raise SnapshotError("No main static-silam.yml run has successful build and Pages deployment jobs")
    artifacts = api(f"{root}/runs/{selected_run['id']}/artifacts")
    selected = select_snapshot([selected_run],
                               {str(selected_run["id"]): artifacts.get("artifacts", [])},
                               workflow_id, jobs)
    return selected


def tree_digest(root: Path) -> str:
    """Hash the immutable data subtrees and top-level source data byte-for-byte."""
    digest = hashlib.sha256()
    entries = []
    for name in ("forecast", "history", "stations", "data", "source-mask.json",
                 "source-mask-europe.json"):
        path = root / name
        if path.is_file():
            entries.append(path)
        elif path.is_dir():
            entries.extend(p for p in path.rglob("*") if p.is_file())
    for path in sorted(entries, key=lambda p: p.relative_to(root).as_posix()):
        rel = path.relative_to(root).as_posix().encode()
        digest.update(len(rel).to_bytes(4, "big")); digest.update(rel)
        size = path.stat().st_size
        digest.update(size.to_bytes(8, "big"))
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    return digest.hexdigest()


def load_json(path, description):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise SnapshotError(f"{description} is missing or invalid: {path}") from error


def validate_site(root: Path, expected_run=None, expected_sha=None):
    if not root.is_dir():
        raise SnapshotError(f"Pages snapshot directory is missing: {root}")
    for name in FRONTEND_FILES:
        path = root / name
        if not path.is_file() or path.stat().st_size == 0:
            raise SnapshotError(f"Required frontend file is missing or empty: {path}")

    for name in ("data/ne_50m_lakes.geojson", "source-mask.json", "source-mask-europe.json"):
        path = root / name
        if not path.is_file() or path.stat().st_size == 0:
            raise SnapshotError(f"Required static data file is missing: {path}")
        if path.suffix in (".json", ".geojson"):
            load_json(path, "Static data")

    for region in ("regional", "europe"):
        manifest_path = root / "forecast" / region / "manifest.json"
        manifest = load_json(manifest_path, f"{region} forecast manifest")
        if not isinstance(manifest, dict):
            raise SnapshotError(f"Invalid {region} forecast manifest shape")
        if manifest.get("region") != region or manifest.get("format") != "silam-daily-f32-gzip-v1":
            raise SnapshotError(f"Unexpected {region} daily forecast format or region")
        if not isinstance(manifest.get("source"), str) or not manifest["source"] or not manifest.get("model_run_utc"):
            raise SnapshotError(f"Daily forecast provenance is missing from {manifest_path}")
        try:
            model_run = datetime.fromisoformat(manifest["model_run_utc"].replace("Z", "+00:00"))
        except (TypeError, ValueError) as error:
            raise SnapshotError(f"Invalid model run timestamp in {manifest_path}") from error
        if model_run.hour != 0:
            raise SnapshotError(f"Daily forecast run is not 00 UTC in {manifest_path}")
        nx, ny = manifest.get("nx"), manifest.get("ny")
        tile, days = manifest.get("tile_size"), manifest.get("days")
        if not all(isinstance(value, int) and value > 0 for value in (nx, ny, tile)):
            raise SnapshotError(f"Invalid dimensions or tile layout in {manifest_path}")
        horizon = 2 if region == "regional" else 5
        if not isinstance(days, list) or len(days) != horizon:
            raise SnapshotError(f"{region} must contain exactly {horizon} complete daily maps")
        try:
            dates = [datetime.strptime(day["date"], "%Y-%m-%d").date() for day in days]
        except (KeyError, TypeError, ValueError) as error:
            raise SnapshotError(f"Invalid daily dates in {manifest_path}") from error
        if any(day != dates[0] + timedelta(days=i) for i, day in enumerate(dates)):
            raise SnapshotError(f"Daily forecast dates are duplicated or non-contiguous in {manifest_path}")
        if dates[0] != model_run.date() or any(day.get("model_run_utc") != manifest["model_run_utc"] for day in days):
            raise SnapshotError(f"Daily forecast date does not match model-run provenance")
        if any(day.get("forecast_hour_start") != 24 * i + 1 or
               day.get("forecast_hour_end") != 24 * (i + 1)
               for i, day in enumerate(days)):
            raise SnapshotError(f"Daily forecast does not use complete +1 through +24 endpoints")
        taxons = manifest.get("taxa")
        if taxons != list(TAXA):
            raise SnapshotError(f"Unexpected taxa in {manifest_path}")
        if manifest.get("variables") != ["cnc_mean", "heatsum_eod", "poll_left_eod"]:
            raise SnapshotError(f"Unexpected daily variables in {manifest_path}")
        aggregation = manifest.get("aggregation", {})
        if not all(aggregation.get(name) for name in manifest["variables"]) or not aggregation.get("missing_values"):
            raise SnapshotError(f"Daily aggregation or missing-data convention is undocumented")
        if any(not isinstance(manifest.get("units", {}).get(name), str) or not manifest["units"][name]
               for name in manifest["variables"]):
            raise SnapshotError(f"Daily map units are missing from {manifest_path}")
        tiles_per_taxon = ((ny + tile - 1) // tile) * ((nx + tile - 1) // tile)
        tile_bytes = 0
        for day in days:
            day_bytes = 0
            for taxon in TAXA:
                folder = root / "forecast" / region / "days" / day["date"] / taxon
                files = list(folder.glob("*.bin.gz")) if folder.is_dir() else []
                if len(files) != tiles_per_taxon or any(path.stat().st_size == 0 for path in files):
                    raise SnapshotError(f"{region}/{day['date']}/{taxon} has invalid daily map tiles")
                day_bytes += sum(path.stat().st_size for path in files)
            if day.get("tile_count") != tiles_per_taxon * len(TAXA) or day.get("compressed_bytes") != day_bytes:
                raise SnapshotError(f"Daily tile count or size does not match {manifest_path}")
            tile_bytes += day_bytes
        if manifest.get("tile_count") != tiles_per_taxon * len(TAXA) * horizon or manifest.get("compressed_bytes") != tile_bytes:
            raise SnapshotError(f"Pollen tile count does not match {manifest_path}")
        region_root = root / "forecast" / region
        unexpected = [path for path in region_root.rglob("*.bin.gz")
                      if "days" not in path.relative_to(region_root).parts]
        if unexpected or (region_root / "weather").exists():
            raise SnapshotError(f"Unexpected hourly full-grid tiles remain under {region_root}")

    for species in ("birch", "hazel"):
        path = root / "forecast" / species / "manifest.json"
        manifest = load_json(path, f"{species} onset manifest")
        if not isinstance(manifest, dict) or manifest.get("species") != species or not isinstance(manifest.get("days"), list):
            raise SnapshotError(f"Invalid {species} onset manifest")

    history = load_json(root / "history" / "index.json", "Grid history index")
    if not isinstance(history, dict) or set(("regional", "europe")) - history.keys():
        raise SnapshotError("Grid history index is missing a required region")
    for region in ("regional", "europe"):
        if not isinstance(history[region], dict) or not isinstance(history[region].get("days"), dict):
            raise SnapshotError(f"Invalid {region} history dates")
        current_dates = [datetime.strptime(day["date"], "%Y-%m-%d").date()
                         for day in load_json(root / "forecast" / region / "manifest.json",
                                              f"{region} forecast manifest")["days"]]
        first_current = min(current_dates)
        if len(history[region]["days"]) > 7:
            raise SnapshotError(f"{region} daily map history exceeds seven prior calendar dates")
        for day in history[region]["days"]:
            try:
                historical_date = datetime.strptime(day, "%Y-%m-%d").date()
            except ValueError as error:
                raise SnapshotError(f"Invalid history date {day!r}") from error
            age = (first_current - historical_date).days
            if not 1 <= age <= 7:
                raise SnapshotError(f"{region} history date {day} overlaps forecast or is older than seven days")
            day_layers = history[region]["days"][day]
            if not isinstance(day_layers, dict):
                raise SnapshotError(f"Invalid {region} {day} history metadata")
            if not isinstance(day_layers.get("model_run_utc"), str) or not day_layers.get("source"):
                raise SnapshotError(f"Missing model-run provenance for {region} history {day}")
            for kind, details in day_layers.items():
                if kind in ("model_run_utc", "source", "ranges"):
                    continue
                if kind not in ("pollen", "onset"):
                    raise SnapshotError(f"Unknown {region} {day} history layer {kind!r}")
                if not isinstance(details, dict) or not isinstance(details.get("size"), int) or details["size"] < 0:
                    raise SnapshotError(f"Invalid {region} {day} {kind} history metadata")
                folder = root / "history" / region / day / kind
                files = list(folder.rglob("*") if folder.is_dir() else [])
                actual = sum(path.stat().st_size for path in files if path.is_file())
                if actual != details["size"]:
                    raise SnapshotError(f"Missing or corrupt {region} {day} {kind} history payload")

    station_meta = load_json(root / "stations" / "metadata.json", "Permanent station archive metadata")
    if not isinstance(station_meta, dict) or not isinstance(station_meta.get("stations"), dict):
        raise SnapshotError("Station archive metadata has an invalid shape")
    provenance = load_json(root / PROVENANCE_NAME, "Pages provenance")
    if not isinstance(provenance, dict) or provenance.get("schema") != 1 or not isinstance(provenance.get("data"), dict):
        raise SnapshotError("Unsupported Pages provenance schema")
    data = provenance["data"]
    if data.get("workflow") != "static-silam.yml" or not data.get("runId") or not data.get("commit"):
        raise SnapshotError("Pages provenance does not identify a full-data run")
    if not re.fullmatch(r"[0-9a-f]{40}", data.get("commit", "")):
        raise SnapshotError("Pages provenance has an invalid full-data commit SHA")
    if expected_run is not None and str(data["runId"]) != str(expected_run):
        raise SnapshotError("Pages provenance run id does not match the selected artifact")
    if expected_sha is not None and data["commit"] != expected_sha:
        raise SnapshotError("Pages provenance commit does not match the selected artifact")
    frontend = provenance.get("frontend")
    if not isinstance(frontend, dict) or not re.fullmatch(r"[0-9a-f]{40}", frontend.get("commit", "")):
        raise SnapshotError("Pages provenance has no valid frontend commit")
    size = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
    if size >= MAX_PAGES_BYTES:
        raise SnapshotError(f"Pages snapshot is {size:,} bytes, above the {MAX_PAGES_BYTES:,}-byte limit")
    return {"bytes": size, "data_digest": tree_digest(root), "provenance": provenance}


def stamp_full(root, run_id, data_sha, frontend_sha, run_url=""):
    validate_required_data(root)
    provenance = {
        "schema": 1,
        "data": {"workflow": "static-silam.yml", "runId": str(run_id),
                 "commit": data_sha, "assembledAt": now_utc(), "runUrl": run_url},
        "frontend": {"commit": frontend_sha, "assembledAt": now_utc()},
    }
    (root / PROVENANCE_NAME).write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    return validate_site(root, run_id, data_sha)


def validate_required_data(root):
    """Validate full-data contents before adding publication provenance."""
    # Full builds write provenance only after all data has been assembled.
    path = root / PROVENANCE_NAME
    existed = path.exists()
    if existed:
        saved = path.read_bytes()
        path.unlink()
    try:
        # validate_site requires provenance, so validate its data contract here
        # using a temporary shape that is immediately removed.
        placeholder = {"schema": 1,
                       "data": {"workflow": "static-silam.yml", "runId": "pending", "commit": "0" * 40},
                       "frontend": {"commit": "0" * 40}}
        path.write_text(json.dumps(placeholder), encoding="utf-8")
        validate_site(root)
    finally:
        path.unlink(missing_ok=True)
        if existed:
            path.write_bytes(saved)


def overlay_frontend(root, frontend_root, run_id, data_sha, frontend_sha):
    before = validate_site(root, run_id, data_sha)
    for name in FRONTEND_FILES:
        source, target = frontend_root / name, root / name
        if not source.is_file() or not source.stat().st_size:
            raise SnapshotError(f"Current main frontend file is missing or empty: {source}")
        target.write_bytes(source.read_bytes())
    provenance = before["provenance"]
    provenance["frontend"] = {"commit": frontend_sha, "assembledAt": now_utc()}
    (root / PROVENANCE_NAME).write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    after = validate_site(root, run_id, data_sha)
    if before["data_digest"] != after["data_digest"]:
        raise SnapshotError("Frontend overlay changed forecast/history/station/static data bytes")
    return after


def unpack_artifact(archive: Path, destination: Path):
    """Safely unpack upload-pages-artifact's nested artifact.tar file."""
    if destination.exists() and any(destination.iterdir()):
        raise SnapshotError(f"Artifact destination is not empty: {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive, mode="r:") as tar:
            members = tar.getmembers()
            total = sum(member.size for member in members if member.isfile())
            if total >= MAX_PAGES_BYTES:
                raise SnapshotError(f"Artifact expands to {total:,} bytes, above the Pages size limit")
            for member in members:
                parts = Path(member.name).parts
                if Path(member.name).is_absolute() or ".." in parts:
                    raise SnapshotError(f"Unsafe artifact path: {member.name}")
                if not (member.isdir() or member.isfile()):
                    raise SnapshotError(f"Unsupported artifact entry type: {member.name}")
            for member in members:
                relative = Path(member.name)
                if str(relative) in ("", "."):
                    continue
                target = destination / relative
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    raise SnapshotError(f"Cannot read artifact member: {member.name}")
                with source, target.open("wb") as output:
                    while block := source.read(1024 * 1024):
                        output.write(block)
    except (OSError, tarfile.TarError) as error:
        raise SnapshotError(f"Pages artifact is corrupt or unreadable: {error}") from error


def write_outputs(selected, path):
    if not path:
        return
    with open(path, "a", encoding="utf-8") as output:
        output.write(f"run_id={selected['run_id']}\n")
        output.write(f"data_sha={selected['sha']}\n")
        output.write(f"created_at={selected['created_at']}\n")
        output.write(f"run_url={selected['url']}\n")
        output.write(f"artifact_size={selected['artifact_size']}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("frontend-files")
    select = sub.add_parser("select")
    select.add_argument("--repo", required=True)
    select.add_argument("--output")
    compatible = sub.add_parser("compatible-frontend")
    compatible.add_argument("repo", type=Path)
    compatible.add_argument("data_sha")
    compatible.add_argument("main_sha")
    current = sub.add_parser("assert-current-data")
    current.add_argument("repo", type=Path)
    current.add_argument("data_sha")
    current.add_argument("main_sha")
    full = sub.add_parser("stamp-full")
    full.add_argument("site", type=Path)
    full.add_argument("--run-id", required=True)
    full.add_argument("--data-sha", required=True)
    full.add_argument("--frontend-sha", required=True)
    full.add_argument("--run-url", default="")
    overlay = sub.add_parser("overlay")
    overlay.add_argument("site", type=Path)
    overlay.add_argument("frontend", type=Path)
    overlay.add_argument("--run-id", required=True)
    overlay.add_argument("--data-sha", required=True)
    overlay.add_argument("--frontend-sha", required=True)
    unpack = sub.add_parser("unpack")
    unpack.add_argument("archive", type=Path)
    unpack.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "frontend-files":
            print("\n".join(FRONTEND_FILES))
        elif args.command == "select":
            selected = select_from_github(args.repo)
            write_outputs(selected, args.output)
            print(json.dumps(selected, indent=2))
        elif args.command == "compatible-frontend":
            print(compatible_frontend_revision(args.repo, args.data_sha, args.main_sha))
        elif args.command == "assert-current-data":
            assert_data_current(args.repo, args.data_sha, args.main_sha)
            print(f"Full-data commit {args.data_sha} is current with main")
        elif args.command == "stamp-full":
            print(json.dumps(stamp_full(args.site, args.run_id, args.data_sha,
                                        args.frontend_sha, args.run_url), indent=2))
        elif args.command == "overlay":
            print(json.dumps(overlay_frontend(args.site, args.frontend, args.run_id,
                                              args.data_sha, args.frontend_sha), indent=2))
        else:
            unpack_artifact(args.archive, args.destination)
            print(f"Safely unpacked {args.archive} to {args.destination}")
    except SnapshotError as error:
        print(f"Snapshot validation failed: {error}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
