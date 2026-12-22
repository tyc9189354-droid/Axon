"""Offline policy tests for real GUI fixture builders and publication evidence."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import build_windows_gui_fixture as build
import verify_windows_gui_upgrade as gui
import verify_native_upgrade as native
import windows_release as publisher


class GuiPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sha = "a" * 40
        self.plan = self.root / "plan.json"
        native.write_json(self.plan, {"identity": gui.fixture_identity(self.sha), "plan": {
            "previous": {"version": "0.1.1"}, "candidate": {"version": "0.2.0"}}})
        self.report = self.root / "report.json"
        self.evidence = {"schema": 1, "kind": gui.REPORT_KIND, "source_sha": self.sha,
                         "platform": gui.ARCH, "previous_version": gui.OLD, "candidate_version": gui.NEW,
                         "plan_sha256": native.digest(self.plan), "passed": True,
                         "checks": {name: True for name in sorted(gui.CHECKS)}}

    def write_report(self):
        self.report.write_text(json.dumps(self.evidence), encoding="utf-8")

    def test_exact_report_passes(self):
        self.write_report()
        gui.validate_gui_report(self.report, self.plan, self.sha)

    def test_rejects_missing_negative_case(self):
        self.evidence["checks"].pop("tamper_rejected")
        self.write_report()
        with self.assertRaises(ValueError):
            gui.validate_gui_report(self.report, self.plan, self.sha)

    def test_rejects_false_restart(self):
        self.evidence["checks"]["automatic_restart"] = False
        self.write_report()
        with self.assertRaises(ValueError):
            gui.validate_gui_report(self.report, self.plan, self.sha)

    def test_rejects_stale_source_or_mutated_plan(self):
        self.write_report()
        with self.assertRaises(ValueError):
            gui.validate_gui_report(self.report, self.plan, "b" * 40)
        self.plan.write_text(self.plan.read_text() + "\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            gui.validate_gui_report(self.report, self.plan, self.sha)

    def test_patch_is_exact_and_does_not_touch_production(self):
        with self.assertRaises(ValueError):
            build.replace_once("a a", "a", "b")
        root = self.root / "worktree"
        (root / "src-tauri/src").mkdir(parents=True)
        config = root / "src-tauri/tauri.conf.json"
        config.write_text(json.dumps({"identifier": "com.axon.studio",
            "app": {"windows": [{"label": "main", "title": "Axon"}]}}))
        path = root / "src-tauri/src/updater.rs"
        path.write_text(build.GITHUB_ENDPOINT + "\n" + build.WINDOWS_ENDPOINT + "\n" + build.ASSET_PREFIX)
        build.patch_fixture(root, candidate=True)
        self.assertEqual(json.loads(config.read_text())["identifier"], build.IDENTIFIER)
        self.assertEqual(json.loads(config.read_text())["app"]["windows"],
                         [{"label": "main", "title": "Axon", "additionalBrowserArgs": build.DEBUG_ARGS}])
        self.assertNotIn("additionalBrowserArgs", (Path(__file__).resolve().parents[1] /
                         "src-tauri/tauri.conf.json").read_text())
        self.assertNotIn("https://", path.read_text())
        self.assertEqual(path.read_text().count(build.LOOPBACK), 3)

    def test_cdp_origin_is_exact(self):
        for url in ("http://tauri.localhost/", "tauri://localhost/index.html"):
            self.assertTrue(gui.is_local_page(url))
        for url in ("http://tauri.localhost.evil/", "http://tauri.localhost:80/",
                    "http://tauri.localhost@evil/", "https://tauri.localhost/", "about:blank"):
            self.assertFalse(gui.is_local_page(url))

    def test_workflows_require_gui_and_protected_publisher(self):
        root = Path(__file__).resolve().parents[1]
        fixture = (root / ".github/workflows/windows-gui-upgrade.yml").read_text()
        signed = (root / ".github/workflows/signed-windows.yml").read_text()
        self.assertIn("workflow_call:", fixture)
        self.assertIn("pull_request:", fixture)
        self.assertNotIn("secrets.", fixture)
        self.assertNotIn("contents: write", fixture)
        self.assertNotIn("environment: desktop-signing", fixture)
        self.assertIn("needs: [verify, native-upgrade, gui-acceptance]", signed)
        self.assertIn("AXON_WINDOWS_UPDATER_ACCEPTED_SHA == github.sha", signed)
        self.assertIn("windows-gui-plan.json windows-gui-report.json", signed)
        self.assertIn("validate_gui_report(gui_report, gui_plan, sha)", (root / "scripts/windows_release.py").read_text())


if __name__ == "__main__":
    unittest.main()
