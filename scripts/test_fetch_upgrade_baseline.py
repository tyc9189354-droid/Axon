"""Protected baseline source selection and failure-closed behavior."""
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from fetch_upgrade_baseline import ASSETS, ARTIFACT, BASELINE_VERSION, REPO, WORKFLOW_PATH, fetch, require_unpublished_bootstrap, select_bootstrap_run


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.dest = Path(self.directory.name) / "baseline"
        self.env = patch.dict(os.environ, {"GITHUB_REPOSITORY": REPO, "GITHUB_REF": "refs/heads/main", "GITHUB_SHA": "b" * 40})
        self.env.start()
        self.addCleanup(self.env.stop)

    def response(self, data=None, error=None):
        return CompletedProcess([], 1 if error else 0, json.dumps(data) if data is not None else "", error or "")

    def bootstrap_responses(self, **changes):
        run = {"id": 42, "workflow_id": 7, "path": WORKFLOW_PATH, "head_sha": "a" * 40,
               "head_branch": "main", "event": "workflow_dispatch",
               "status": "completed", "conclusion": "success"}
        run.update(changes)
        jobs = {"jobs": [{"name": name, "status": "completed", "conclusion": "success"}
                         for name in ("Confirm first-release bootstrap", "Bootstrap candidate (windows-x64)",
                                      "Bootstrap candidate (macos-arm64)", "Independently verify bootstrap baseline")]}
        return [self.response({"id": 7, "path": WORKFLOW_PATH}),
                self.response({"workflow_runs": [{"id": 42}]}),
                self.response(run),
                self.response({"status": "ahead", "merge_base_commit": {"sha": "a" * 40}}),
                self.response(jobs)]

    def test_first_baseline_verified_main_run_only(self):
        responses = [self.response(error="HTTP 404"), *self.bootstrap_responses()]
        def fake_gh(*args):
            if args[:2] == ("run", "download"):
                self.dest.mkdir()
                (self.dest / "latest.json").write_text(json.dumps({"version": BASELINE_VERSION}))
                return self.response()
            return responses.pop(0)
        with patch("fetch_upgrade_baseline.gh", side_effect=fake_gh) as gh:
            fetch(self.dest)
            self.assertEqual(gh.call_args_list[-1].args[:4], ("run", "download", "42", "--repo"))
            self.assertIn(ARTIFACT, gh.call_args_list[-1].args)

    def test_reject_wrong_ref_workflow_or_failed_run(self):
        for changes in ({"head_branch": "fix"}, {"workflow_id": 999},
                        {"path": ".github/workflows/other.yml"}, {"event": "push"},
                        {"conclusion": "failure"}, {"head_sha": "bad"}):
            with self.subTest(changes=changes), patch("fetch_upgrade_baseline.gh", side_effect=self.bootstrap_responses(**changes)):
                with self.assertRaisesRegex(RuntimeError, "No verified"):
                    select_bootstrap_run()

    def test_reject_nonancestor_run_or_skipped_job(self):
        for index, replacement in ((3, {"status": "diverged", "merge_base_commit": {"sha": "a"*40}}),
                                   (4, {"jobs": [{"name": "Independently verify bootstrap baseline",
                                                   "status": "completed", "conclusion": "skipped"}]})):
            responses = self.bootstrap_responses()
            responses[index] = self.response(replacement)
            with patch("fetch_upgrade_baseline.gh", side_effect=responses):
                with self.assertRaisesRegex(RuntimeError, "No verified"):
                    select_bootstrap_run()

    def test_no_verified_baseline_never_falls_back_to_old_run(self):
        with patch("fetch_upgrade_baseline.gh", side_effect=[self.response(error="HTTP 404"),
                self.response({"id": 7, "path": WORKFLOW_PATH}), self.response({"workflow_runs": []})]) as gh:
            with self.assertRaisesRegex(RuntimeError, "No verified"):
                fetch(self.dest)
            self.assertFalse(self.dest.exists())
            self.assertFalse(any(call.args[:2] == ("run", "download") for call in gh.call_args_list))

    def test_wrong_bootstrap_version_rejected(self):
        self.dest.mkdir()
        (self.dest / "latest.json").write_text('{"version": "0.1.0"}')
        # Simulate the artifact being created only during the download.
        self.dest.rename(self.dest.with_name("fixture"))
        def download(*args):
            if args[:2] == ("run", "download"):
                self.dest.with_name("fixture").rename(self.dest)
                return self.response()
            return self.response(error="HTTP 404")
        with patch("fetch_upgrade_baseline.select_bootstrap_run", return_value="42"), patch("fetch_upgrade_baseline.gh", side_effect=download):
            with self.assertRaisesRegex(ValueError, "bootstrap version"):
                fetch(self.dest)

    def test_bootstrap_preflight_refuses_public_or_unreadable_version(self):
        for error in (None, "HTTP 403"):
            with self.subTest(error=error), patch("fetch_upgrade_baseline.require_protected_request"), patch("fetch_upgrade_baseline.gh", return_value=self.response(error=error)):
                with self.assertRaisesRegex(RuntimeError, "no stable release"):
                    require_unpublished_bootstrap()
        with patch("fetch_upgrade_baseline.require_protected_request"), patch("fetch_upgrade_baseline.gh", return_value=self.response(error="HTTP 404")) as gh:
            require_unpublished_bootstrap()
            self.assertEqual(gh.call_count, 3)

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
