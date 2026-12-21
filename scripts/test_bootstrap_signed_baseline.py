"""Regression checks for the protected, unpublished baseline preparation."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bootstrap_signed_baseline as bootstrap


class BootstrapBaselineTests(unittest.TestCase):
    def test_main_hosted_exact_dispatch_required(self):
        valid = {"GITHUB_REPOSITORY": bootstrap.REPO, "GITHUB_REF": "refs/heads/main",
                 "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_ACTIONS": "true",
                 "RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_SHA": "a" * 40}
        with patch.dict(os.environ, valid, clear=True), patch.object(bootstrap, "git", return_value="a" * 40):
            bootstrap.require_protected_request()
            for name, wrong in (("GITHUB_REF", "refs/heads/fix"), ("GITHUB_EVENT_NAME", "push"),
                                ("GITHUB_REPOSITORY", "other/repo"), ("GITHUB_ACTIONS", "false"),
                                ("RUNNER_ENVIRONMENT", "self-hosted"), ("GITHUB_SHA", "b" * 40)):
                with self.subTest(name=name), patch.dict(os.environ, {name: wrong}):
                    with self.assertRaisesRegex(RuntimeError, "protected main"):
                        bootstrap.require_protected_request()

    def test_version_preparation_requires_exact_historical_source_and_clean_repo(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            prior = root / "baseline-source"
            prior.mkdir()
            with patch.object(bootstrap, "ROOT", root), patch.object(bootstrap, "require_protected_request"):
                for responses in (["f" * 40], [bootstrap.PRIOR_SOURCE, " M src/example.py"]):
                    with patch.object(bootstrap, "git", side_effect=responses), patch.object(bootstrap, "bump") as bump:
                        with self.assertRaisesRegex(RuntimeError, "clean checkout"):
                            bootstrap.prepare(prior)
                        bump.assert_not_called()
                with patch.object(bootstrap, "git", side_effect=[bootstrap.PRIOR_SOURCE, "", "\n".join(bootstrap.FILES)]), \
                     patch.object(bootstrap, "checked_version", side_effect=["0.1.0", "0.1.1"]), \
                     patch.object(bootstrap, "bump") as bump:
                    bootstrap.prepare(prior)
                    bump.assert_called_once_with(prior, "0.1.1")

    def test_detect_unexpected_source_delta(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            prior = root / "baseline-source"
            prior.mkdir()
            with patch.object(bootstrap, "ROOT", root), patch.object(bootstrap, "require_protected_request"), \
                 patch.object(bootstrap, "git", side_effect=[bootstrap.PRIOR_SOURCE, "", "backend/app/main.py"]), \
                 patch.object(bootstrap, "checked_version", return_value="0.1.0"), patch.object(bootstrap, "bump"):
                with self.assertRaisesRegex(RuntimeError, "Unexpected baseline source"):
                    bootstrap.prepare(prior)

    def test_bootstrap_workflow_is_manual_pinned_and_has_no_release_write(self):
        source = (bootstrap.ROOT / bootstrap.WORKFLOW_PATH).read_text()
        self.assertIn("workflow_dispatch:", source)
        self.assertNotIn("\n  push:", source)
        self.assertIn("contents: read", source)
        self.assertNotIn("contents: write", source)
        self.assertNotIn("inputs.", source)
        self.assertIn(f"ref: '{bootstrap.PRIOR_SOURCE}'", source)
        self.assertIn("environment: desktop-signing", source)
        self.assertIn("github.ref == 'refs/heads/main'", source)
        self.assertIn("python scripts/bootstrap_signed_baseline.py prepare", source)
        self.assertIn("python scripts/bootstrap_signed_baseline.py stage signed-input bootstrap-output", source)
        self.assertIn("name: verified-signed-bootstrap-baseline", source)
        self.assertIn("python scripts/smoke_installer_runtime.py --runtime", source)
        self.assertEqual(source.count("python scripts/fetch_upgrade_baseline.py --check-bootstrap"), 2)
        self.assertIn("command -v minisign", source)
        self.assertIn("bundle: 'app,dmg'", source)


if __name__ == "__main__":
    unittest.main()
