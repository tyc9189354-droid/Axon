"""Windows release isolation and fail-closed policy tests (no network or real key)."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import stable_release as stable
import verify_native_upgrade as native
import windows_release as win


class WindowsReleaseTests(unittest.TestCase):
    def test_windows_history_ignores_dual_and_preview(self):
        releases = [{"tag_name": "v0.2.0", "draft": False, "prerelease": False},
                    {"tag_name": "v0.3.0-preview.gabc", "draft": False, "prerelease": True},
                    {"tag_name": "windows-v0.2.0", "draft": False, "prerelease": False}]
        with patch.object(stable, "all_releases", return_value=releases):
            self.assertEqual(win.newest(win.history("repo")), "0.2.0")
            with patch.object(stable, "optional_api", return_value=releases[0]):
                releases[0]["id"] = 1
                self.assertEqual(stable.prior_version("repo"), "0.2.0")

    def test_windows_draft_refused(self):
        with patch.object(stable, "all_releases", return_value=[
            {"tag_name": "windows-v0.2.0", "draft": True, "prerelease": False}]):
            with self.assertRaises(RuntimeError):
                win.history("repo")

    def test_wrong_acceptance_sha_blocks_before_network(self):
        env = {"GITHUB_REPOSITORY": stable.REPOSITORY, "GITHUB_REF": "refs/heads/main",
               "GITHUB_SHA": "a" * 40, "GITHUB_EVENT_NAME": "workflow_dispatch",
               "AXON_WINDOWS_STABLE_RELEASE_ENABLED": "1", "AXON_WINDOWS_UPDATER_ACCEPTED_SHA": "b" * 40,
               "AXON_NATIVE_UPDATER_ACCEPTED": "1"}
        with patch.object(win, "checked_api") as api:
            with self.assertRaisesRegex(RuntimeError, "real GUI acceptance"):
                win.publish(None, None, None, None, env=env)
            api.assert_not_called()

    def test_remote_layout_does_not_expose_global_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            source, output = Path(root) / "source", Path(root) / "out"
            source.mkdir()
            for name in (win.NAME, win.NAME + ".sig", "latest.json"):
                (source / name).write_bytes(b"fixture")
            assets = win.remote_layout(source, output)
            self.assertEqual(set(assets), {win.NAME, win.NAME + ".sig", win.MANIFEST, "SHA256SUMS.txt"})
            self.assertFalse((output / "latest.json").exists())

    def test_windows_only_latest_is_not_dual_prior(self):
        release = {"tag_name": "windows-v0.2.0", "draft": False, "prerelease": False}
        with patch.object(stable, "all_releases", return_value=[release]), patch.object(stable, "optional_api", return_value=release):
            self.assertIsNone(stable.prior_version("repo"))

    def test_workflow_has_no_mac_dependency_and_only_publisher_can_write(self):
        workflow = (Path(__file__).parents[1] / ".github/workflows/signed-windows.yml").read_text()
        upstream, publish = workflow.split("\n  publish:", 1)
        self.assertNotIn("macos-", workflow)
        self.assertNotIn("contents: write", upstream)
        self.assertIn("needs: [verify, native-upgrade, gui-acceptance]", publish)
        self.assertIn("AXON_WINDOWS_UPDATER_ACCEPTED_SHA == github.sha", publish)
        self.assertNotIn("TAURI_SIGNING_PRIVATE_KEY", publish)
        self.assertIn("--platform windows-x64", upstream)
        self.assertIn("desktop-signing", upstream)


if __name__ == "__main__":
    unittest.main()
