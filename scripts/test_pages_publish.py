"""Offline regression tests for safe Pages artifact selection and UI overlays."""
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from datetime import date, timedelta

import pages_publish as pages


SHA_A = "a" * 40
SHA_B = "b" * 40


def make_site(root, run_id="10", data_sha=SHA_A):
    root.mkdir(parents=True, exist_ok=True)
    for name in pages.FRONTEND_FILES:
        (root / name).write_text(f"old frontend: {name}\n")
    (root / "source-mask.json").write_text("{}\n")
    (root / "source-mask-europe.json").write_text("{}\n")
    lake = root / "data" / "ne_50m_lakes.geojson"
    lake.parent.mkdir(parents=True, exist_ok=True)
    lake.write_text('{"type":"FeatureCollection","features":[]}\n')
    (root / "stations").mkdir(exist_ok=True)
    (root / "stations" / "metadata.json").write_text('{"schema":1,"stations":{}}\n')
    for region in ("regional", "europe"):
        folder = root / "forecast" / region
        horizon=2 if region=="regional" else 5
        days=[]
        for offset in range(horizon):
            day=(date(2027,1,1)+timedelta(days=offset)).isoformat()
            day_bytes=0
            for taxon in pages.TAXA:
                path=folder / "days" / day / taxon / "0_0.bin.gz"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"compressed forecast tile")
                day_bytes+=path.stat().st_size
            days.append({"date":day,"forecast_hour_start":offset*24+1,
                         "model_run_utc":"2027-01-01T00:00:00+00:00",
                         "forecast_hour_end":(offset+1)*24,"tile_count":len(pages.TAXA),
                         "compressed_bytes":day_bytes})
        variables=["cnc_mean","heatsum_eod","poll_left_eod"]
        manifest = {"format":"silam-daily-f32-gzip-v1", "region":region,
                    "source":"https://example.test/run.nc4","model_run_utc":"2027-01-01T00:00:00+00:00",
                    "nx":1, "ny":1, "tile_size":32, "days":days,
                    "taxa":list(pages.TAXA),"variables":variables,
                    "aggregation":{**{name:"documented" for name in variables},
                                   "missing_values":"NaN is missing; exact zero retained"},
                    "units":{name:"unit" for name in variables},
                    "tile_count":len(pages.TAXA)*horizon,
                    "compressed_bytes":sum(d["compressed_bytes"] for d in days),
                    "projection":{"pole":26.7 if region=="regional" else 30,
                                  "centralLon":15 if region=="regional" else 0},
                    "x0":0,"y0":0,"dx":1,"dy":1}
        (folder / "manifest.json").write_text(json.dumps(manifest))
    for species in ("birch", "hazel"):
        folder = root / "forecast" / species
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "manifest.json").write_text(json.dumps({"species":species,"days":[]}))
    history = root / "history"
    history.mkdir(exist_ok=True)
    (history / "index.json").write_text(json.dumps({
        region:{"grid":{"nx":1,"ny":1,"x0":0,"y0":0,"dx":1,"dy":1,
                        "projection":{"pole":26.7 if region=="regional" else 30,
                                      "centralLon":15 if region=="regional" else 0}},"days":{}}
        for region in ("regional","europe")
    }))
    provenance = {"schema":1,
                  "data":{"workflow":"static-silam.yml","runId":str(run_id),"commit":data_sha,
                          "assembledAt":"2027-01-01T00:00:00+00:00","runUrl":""},
                  "frontend":{"commit":SHA_A,"assembledAt":"2027-01-01T00:00:00+00:00"}}
    (root / pages.PROVENANCE_NAME).write_text(json.dumps(provenance))


class PagesPublishTest(unittest.TestCase):
    def test_artifact_selection_is_exact_workflow_latest_success_and_unexpired(self):
        runs = [
            {"id":9,"workflow_id":5,"head_branch":"main","status":"completed",
             "conclusion":"success","created_at":"2027-01-01T09:00:00Z","head_sha":SHA_A},
            {"id":10,"workflow_id":5,"head_branch":"main","status":"completed",
             "conclusion":"failure","created_at":"2027-01-02T09:00:00Z","head_sha":SHA_B},
            {"id":11,"workflow_id":6,"head_branch":"main","status":"completed",
             "conclusion":"success","created_at":"2027-01-03T09:00:00Z","head_sha":SHA_A},
            {"id":12,"workflow_id":5,"head_branch":"feature","status":"completed",
             "conclusion":"success","created_at":"2027-01-04T09:00:00Z","head_sha":SHA_A},
            {"id":13,"workflow_id":5,"head_branch":"main","status":"in_progress",
             "conclusion":None,"created_at":"2027-01-05T09:00:00Z","head_sha":SHA_A},
        ]
        artifacts = {"9":[{"name":"github-pages","expired":False,"size_in_bytes":999}],
                     "10":[{"name":"other","expired":False,"size_in_bytes":100},
                           {"name":"github-pages","expired":False,"size_in_bytes":773_000_000}]}
        jobs = {"9":[{"name":"build","conclusion":"success"},{"name":"deploy","conclusion":"success"}],
                "10":[{"name":"build","conclusion":"success"},{"name":"deploy","conclusion":"success"}],
                "11":[{"name":"build","conclusion":"success"},{"name":"deploy","conclusion":"success"}]}
        self.assertEqual(pages.select_snapshot(runs, artifacts, 5, jobs)["run_id"], "10")

    def test_latest_missing_or_expired_artifact_fails_without_rollback(self):
        runs = [{"id":10,"workflow_id":5,"head_branch":"main","status":"completed",
                 "conclusion":"success","created_at":"2027-01-02T09:00:00Z","head_sha":SHA_A},
                {"id":9,"workflow_id":5,"head_branch":"main","status":"completed",
                 "conclusion":"success","created_at":"2027-01-01T09:00:00Z","head_sha":SHA_B}]
        old = {"9":[{"name":"github-pages","expired":False,"size_in_bytes":99}]}
        jobs = {str(run["id"]):[{"name":"build","conclusion":"success"},
                                 {"name":"deploy","conclusion":"success"}] for run in runs}
        with self.assertRaisesRegex(pages.SnapshotError, "no github-pages"):
            pages.select_snapshot(runs, old, 5, jobs)
        old["10"] = [{"name":"github-pages","expired":True,"size_in_bytes":99}]
        with self.assertRaisesRegex(pages.SnapshotError, "expired"):
            pages.select_snapshot(runs, old, 5, jobs)

    def test_overlay_updates_allowlisted_frontend_and_preserves_every_data_byte(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            site, frontend = work / "site", work / "frontend"
            make_site(site)
            frontend.mkdir()
            for name in pages.FRONTEND_FILES:
                (frontend / name).write_text(f"new frontend: {name}\n")
            old_digest = pages.tree_digest(site)
            result = pages.overlay_frontend(site, frontend, "10", SHA_A, SHA_B)
            self.assertEqual(old_digest, result["data_digest"])
            self.assertEqual(pages.tree_digest(site), old_digest)
            self.assertTrue((site / "index.html").read_text().startswith("new frontend"))
            provenance = json.loads((site / pages.PROVENANCE_NAME).read_text())
            self.assertEqual(provenance["data"]["commit"], SHA_A)
            self.assertEqual(provenance["frontend"]["commit"], SHA_B)

    def test_full_build_stamps_data_and_frontend_provenance(self):
        with tempfile.TemporaryDirectory() as work:
            site = Path(work) / "site"
            make_site(site)
            (site / pages.PROVENANCE_NAME).unlink()
            result = pages.stamp_full(site, "22", SHA_B, SHA_A, "https://example.test/run/22")
            provenance = result["provenance"]
            self.assertEqual(provenance["data"]["runId"], "22")
            self.assertEqual(provenance["data"]["commit"], SHA_B)
            self.assertEqual(provenance["frontend"]["commit"], SHA_A)

    def test_missing_corrupt_or_incompatible_snapshot_fails(self):
        with tempfile.TemporaryDirectory() as work:
            site = Path(work) / "site"
            make_site(site)
            (site / "forecast" / "europe" / "manifest.json").write_text("{")
            with self.assertRaisesRegex(pages.SnapshotError, "missing or invalid"):
                pages.validate_site(site, "10", SHA_A)
            (site / "forecast" / "europe" / "manifest.json").write_text("[]")
            with self.assertRaisesRegex(pages.SnapshotError, "manifest shape"):
                pages.validate_site(site, "10", SHA_A)
            make_site(site)
            (site / "forecast" / "regional" / "days" / "2027-01-01" / "BIRCH_m22" / "0_0.bin.gz").unlink()
            with self.assertRaisesRegex(pages.SnapshotError, "invalid daily map tiles"):
                pages.validate_site(site, "10", SHA_A)
            make_site(site)
            with self.assertRaisesRegex(pages.SnapshotError, "run id"):
                pages.validate_site(site, "11", SHA_A)
            (site / "stations" / "metadata.json").unlink()
            with self.assertRaisesRegex(pages.SnapshotError, "metadata is missing"):
                pages.validate_site(site, "10", SHA_A)

    def test_frontend_overlay_rejects_old_hourly_schema_and_published_hourly_weather(self):
        with tempfile.TemporaryDirectory() as work:
            site=Path(work)/"site"
            make_site(site)
            manifest_path=site/"forecast/europe/manifest.json"
            manifest=json.loads(manifest_path.read_text())
            manifest["format"]="silam-f32-gzip-v2"
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(pages.SnapshotError,"daily forecast format"):
                pages.validate_site(site,"10",SHA_A)
            make_site(site)
            weather=site/"forecast/regional/weather/0_0.bin.gz"
            weather.parent.mkdir(parents=True)
            weather.write_bytes(b"old hourly grid")
            with self.assertRaisesRegex(pages.SnapshotError,"Unexpected hourly full-grid tiles"):
                pages.validate_site(site,"10",SHA_A)

    def test_artifact_unpack_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            archive = root / "bad.tar"
            source = root / "payload"
            source.write_text("bad")
            with tarfile.open(archive, "w") as tar:
                tar.add(source, arcname="../outside")
            with self.assertRaisesRegex(pages.SnapshotError, "Unsafe artifact path"):
                pages.unpack_artifact(archive, root / "site")
            self.assertFalse((root / "outside").exists())

    def test_change_classes_separate_frontend_data_and_tests(self):
        self.assertEqual(pages.classify_changes(["index.html", "weather.js", "point-series.js"]),
                         {"full":False,"frontend":True})
        self.assertEqual(pages.classify_changes(["source-mask.json", "data/ne_50m_lakes.geojson"]),
                         {"full":True,"frontend":False})
        self.assertEqual(pages.classify_changes(["index.html", "source-mask.json"]),
                         {"full":True,"frontend":True})
        self.assertEqual(pages.classify_changes(["docs/station-weather.md", "scripts/test_weather.mjs"]),
                         {"full":False,"frontend":False})

    def test_live_probe_and_ci_changes_do_not_block_frontend(self):
        changed = [".github/workflows/test-daily-silam-maps.yml",
                   "scripts/probe_live_silam.mjs", "cloudflare-worker.js",
                   "scripts/test_timeline.mjs", "docs/issue-22-live-diagnosis.md",
                   "index.html", "history.js", "birch-viewer.js"]
        self.assertEqual(pages.classify_changes(changed),
                         {"full":False,"frontend":True})
        self.assertEqual(pages.classify_changes(["./.github/workflows/test-daily-silam-maps.yml"]),
                         {"full":False,"frontend":False})
        self.assertEqual(pages.classify_changes([".github/workflows/static-silam.yml"]),
                         {"full":True,"frontend":False})
        self.assertEqual(pages.classify_changes(["scripts/unknown_data_generator.py"]),
                         {"full":True,"frontend":False})

    def test_compatible_revision_stops_before_new_data_and_mixed_commit(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)
            def git(*args):
                return subprocess.run(["git", "-C", str(repo), *args], check=True,
                                      text=True, stdout=subprocess.PIPE).stdout.strip()
            git("init", "-b", "main")
            git("config", "user.name", "Pages test")
            git("config", "user.email", "pages@example.test")
            (repo / "index.html").write_text("base\n")
            (repo / "source-mask.json").write_text("{}\n")
            (repo / "forecast-input").write_text("run 1\n")
            git("add", ".")
            git("commit", "-m", "full data snapshot")
            data_sha = git("rev-parse", "HEAD")
            (repo / "index.html").write_text("frontend fix\n")
            git("commit", "-am", "frontend only")
            (repo / "docs.md").write_text("report\n")
            git("add", "docs.md")
            git("commit", "-m", "docs only")
            (repo / ".github" / "workflows").mkdir(parents=True)
            (repo / ".github" / "workflows" / "test-daily-silam-maps.yml").write_text("test\n")
            (repo / "scripts").mkdir()
            (repo / "scripts" / "probe_live_silam.mjs").write_text("// probe only\n")
            (repo / "index.html").write_text("new frontend\n")
            git("add", ".")
            git("commit", "-m", "live probe and frontend")
            compatible = git("rev-parse", "HEAD")
            self.assertEqual(pages.compatible_frontend_revision(repo, data_sha, compatible), compatible)
            (repo / "index.html").write_text("mixed update\n")
            (repo / "source-mask.json").write_text('{"new":true}\n')
            git("add", ".")
            git("commit", "-m", "mixed frontend and data")
            (repo / "index.html").write_text("later UI\n")
            git("commit", "-am", "frontend after unbuilt data")
            latest = git("rev-parse", "HEAD")
            self.assertEqual(pages.compatible_frontend_revision(repo, data_sha, latest), compatible)
            with self.assertRaisesRegex(pages.SnapshotError, "newer data"):
                pages.assert_data_current(repo, data_sha, latest)

    def test_both_workflows_share_serial_queue_without_pending_replacement(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("static-silam.yml", "frontend-pages.yml"):
            text = (root / ".github" / "workflows" / name).read_text()
            self.assertIn("group: static-silam-pages", text)
            self.assertIn("queue: max", text)
            self.assertIn("cancel-in-progress: false", text)
            if name == "frontend-pages.yml":
                for path in pages.FRONTEND_FILES:
                    self.assertIn(f"- '{path}'", text)
            else:
                for path in pages.FRONTEND_FILES:
                    self.assertNotIn(f"- '{path}'", text)
                for path in ("source-mask.json", "source-mask-europe.json", "data/**",
                             ".github/workflows/build-europe-mask.yml", "scripts/build_source_mask.py",
                             ".github/workflows/backfill-temperature.yml",
                             ".github/workflows/validate-birch-model.yml",
                             ".github/workflows/validate-corylus-model.yml",
                             "scripts/backfill_temperature.py"):
                    self.assertIn(f"- '{path}'", text)
        backfill = (root / ".github" / "workflows" / "backfill-temperature.yml").read_text()
        self.assertNotIn("  push:", backfill)
        self.assertIn("if: github.ref == 'refs/heads/main'", backfill)
        self.assertIn("GITHUB_EVENT_NAME\" == 'workflow_dispatch'", backfill)
        self.assertIn("gh workflow run static-silam.yml --ref main", backfill)
        for name in ("validate-birch-model.yml", "validate-corylus-model.yml"):
            workflow = (root / ".github" / "workflows" / name).read_text()
            self.assertIn("if: github.event_name == 'release'", workflow)
            self.assertIn("GH_REPO: ${{ github.repository }}", workflow)
            self.assertIn("gh workflow run static-silam.yml --ref main", workflow)
        full = (root / ".github" / "workflows" / "static-silam.yml").read_text()
        self.assertIn("if: github.ref == 'refs/heads/main' && !cancelled()", full)


if __name__ == "__main__":
    unittest.main()
