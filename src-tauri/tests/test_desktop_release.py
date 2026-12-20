"""Offline release gate tests: no actual GitHub mutation."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("desktop_release", ROOT / "scripts/desktop_release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class DesktopReleaseTests(unittest.TestCase):
    def fixtures(self, root):
        source, dest = root / "input", root / "output"
        for artifact, (_, name) in release.ASSETS.items():
            directory = source / artifact
            directory.mkdir(parents=True)
            data = (b"MZ" + b"x" * 2048 if name.endswith(".exe")
                    else b"x" * 2048 + b"koly" + b"x" * 508)
            (directory / name).write_bytes(data)
        return source, dest

    def test_prepare_rejects_duplicate_and_creates_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = self.fixtures(Path(tmp))
            release.prepare(source, dest)
            self.assertIn(release.digest(dest / "Axon-windows-x64.exe"), (dest / "SHA256SUMS.txt").read_text())
            (source / "Axon-windows-x64" / "duplicate.exe").write_bytes(b"MZ" + b"x" * 2048)
            with self.assertRaises(ValueError):
                release.prepare(source, Path(tmp) / "duplicate")

    def test_no_publish_from_validation_branch_or_tampered_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = self.fixtures(Path(tmp))
            release.prepare(source, dest)
            environment = {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_SHA": "a"*40,
                           "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/release-validation"}
            with patch.dict(os.environ, environment), patch.object(release, "gh") as gh:
                with self.assertRaises(RuntimeError):
                    release.publish(dest)
                gh.assert_not_called()
            environment["GITHUB_REF"] = "refs/heads/main"
            with (dest / "Axon-windows-x64.exe").open("ab") as f:
                f.write(b"tampered")
            with patch.dict(os.environ, environment), patch.object(release, "gh") as gh:
                with self.assertRaises(ValueError):
                    release.publish(dest)
                gh.assert_not_called()

    def test_failed_required_check_blocks_publication(self):
        failure = {"head_sha": "a"*40, "head_branch": "main", "id": 3,
                   "status": "completed", "conclusion": "failure"}
        with patch.object(release, "checked_api", return_value={"workflow_runs": [failure]}):
            with self.assertRaises(RuntimeError):
                release.wait_for_checks("owner/repo", "a"*40)

    def test_exact_successful_checks_only(self):
        good = {"head_sha": "a"*40, "head_branch": "main", "id": 5,
                "status": "completed", "conclusion": "success"}
        with patch.object(release, "checked_api", return_value={"workflow_runs": [good]}) as api:
            release.wait_for_checks("owner/repo", "a"*40)
            self.assertEqual(api.call_count, 2)


if __name__ == "__main__":
    unittest.main()
