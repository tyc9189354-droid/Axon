"""Protected baseline source selection and failure-closed behavior."""
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from fetch_upgrade_baseline import ASSETS, FIRST_RUN, FIRST_SHA, REPO, fetch


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.dest = Path(self.directory.name) / "baseline"
        self.env = patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO, "GITHUB_REF": "refs/heads/main"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def response(self, data=None, error=None):
        return CompletedProcess([], 1 if error else 0, json.dumps(data) if data is not None else "", error or "")

    def test_first_baseline_known_run_only(self):
        run = {"head_sha": FIRST_SHA, "head_branch": "main", "status": "completed", "conclusion": "success"}
        with patch("fetch_upgrade_baseline.gh", side_effect=[self.response(error="HTTP 404"), self.response(run), self.response()]) as gh:
            fetch(self.dest)
            self.assertEqual(gh.call_args_list[-1].args[:4], ("run", "download", FIRST_RUN, "--repo"))

    def test_wrong_sha_or_api_failure_stops(self):
        for error, run in (("HTTP 403", None), ("HTTP 404", {"head_sha": "f" * 40})):
            with self.subTest(error=error), patch("fetch_upgrade_baseline.gh", side_effect=[self.response(error=error), self.response(run)]):
                with self.assertRaises(RuntimeError):
                    fetch(self.dest)
                self.assertFalse(self.dest.exists())

    def test_latest_stable_downloads_exact_assets(self):
        release = {"tag_name": "v0.2.0", "draft": False, "prerelease": False, "assets": [{"name": name} for name in ASSETS]}
        ref = {"object": {"type": "commit", "sha": "a" * 40}}
        with patch("fetch_upgrade_baseline.gh", side_effect=[self.response(release), self.response(ref), *[self.response() for _ in ASSETS], self.response(ref)]) as gh:
            fetch(self.dest)
            downloads = [c.args for c in gh.call_args_list if c.args[:2] == ("release", "download")]
            self.assertEqual({c[c.index("--pattern") + 1] for c in downloads}, set(ASSETS))

    def test_preview_or_wrong_assets_rejected(self):
        for tag, draft, prerelease, assets in (("v0.2.0-preview", False, True, ASSETS), ("v0.2.0", True, False, ASSETS), ("v0.2.0", False, False, ASSETS[:-1])):
            with patch("fetch_upgrade_baseline.gh", return_value=self.response({"tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": [{"name": n} for n in assets]})):
                with self.assertRaises(ValueError):
                    fetch(self.dest)
        self.assertFalse(self.dest.exists())

    def test_branch_cannot_fetch_protected_baseline(self):
        with patch.dict(os.environ, {"GITHUB_REF":"refs/heads/phase14-validation"}), patch("fetch_upgrade_baseline.gh") as gh:
            with self.assertRaises(RuntimeError):
                fetch(self.dest)
            gh.assert_not_called()
