"""macOS release isolation and fail-closed policy tests (no network or real key)."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import macos_release as mac
import stable_release as stable


class MacosReleaseTests(unittest.TestCase):
    def test_macos_history_ignores_dual_windows_and_preview(self):
        releases = [{"tag_name": "v0.2.0", "draft": False, "prerelease": False},
                    {"tag_name": "windows-v0.2.0", "draft": False, "prerelease": False},
                    {"tag_name": "macos-v0.3.0-preview.gabc", "draft": False, "prerelease": True},
                    {"tag_name": "macos-v0.2.0", "draft": False, "prerelease": False}]
        with patch.object(stable, "all_releases", return_value=releases):
            self.assertEqual(mac.newest(mac.history("repo")), "0.2.0")
            with patch.object(stable, "optional_api", return_value=releases[0]):
                releases[0]["id"] = 1
                self.assertEqual(stable.prior_version("repo"), "0.2.0")

    def test_macos_draft_refused(self):
        with patch.object(stable, "all_releases", return_value=[
            {"tag_name": "macos-v0.2.0", "draft": True, "prerelease": False}]):
            with self.assertRaises(RuntimeError):
                mac.history("repo")

    def test_wrong_acceptance_sha_blocks_before_network(self):
        env = {"GITHUB_REPOSITORY": stable.REPOSITORY, "GITHUB_REF": "refs/heads/main",
               "GITHUB_SHA": "a" * 40, "GITHUB_EVENT_NAME": "workflow_dispatch",
               "AXON_MACOS_STABLE_RELEASE_ENABLED": "1", "AXON_MACOS_UPDATER_ACCEPTED_SHA": "b" * 40,
               "AXON_NATIVE_UPDATER_ACCEPTED": "1"}
        with patch.object(mac, "checked_api") as api:
            with self.assertRaisesRegex(RuntimeError, "real GUI acceptance"):
                mac.publish(None, None, None, None, env)
            api.assert_not_called()

    def test_remote_layout_does_not_expose_global_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            source, output = Path(root) / "source", Path(root) / "out"
            source.mkdir()
            for name in (mac.NAME, mac.NAME + ".sig", mac.DMG, "latest.json"):
                (source / name).write_bytes(b"fixture")
            assets = mac.remote_layout(source, output)
            self.assertEqual(set(assets), {mac.NAME, mac.NAME + ".sig", mac.DMG, mac.MANIFEST, "SHA256SUMS.txt"})
            self.assertFalse((output / "latest.json").exists())

    def test_macos_only_latest_is_not_dual_prior(self):
        release = {"tag_name": "macos-v0.2.0", "draft": False, "prerelease": False}
        with patch.object(stable, "all_releases", return_value=[release]), patch.object(stable, "optional_api", return_value=release):
            self.assertIsNone(stable.prior_version("repo"))

    def test_workflow_has_no_windows_dependency_uses_self_hosted_and_only_publisher_writes(self):
        workflow = (Path(__file__).parents[1] / ".github/workflows/signed-macos.yml").read_text()
        upstream, publish = workflow.split("\n  publish:", 1)
        self.assertNotIn("windows-", workflow)
        self.assertNotIn("macos-15", workflow)
        self.assertIn("[self-hosted, macOS, ARM64]", upstream)
        self.assertNotIn("contents: write", upstream)
        self.assertIn("needs: [verify, native-upgrade]", publish)
        self.assertIn("AXON_MACOS_UPDATER_ACCEPTED_SHA == github.sha", publish)
        self.assertNotIn("TAURI_SIGNING_PRIVATE_KEY", publish)
        self.assertIn("--platform macos-arm64", upstream)
        self.assertIn("desktop-signing", upstream)


if __name__ == "__main__":
    unittest.main()
