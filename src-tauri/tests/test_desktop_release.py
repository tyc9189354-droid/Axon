"""Offline release gate tests: no actual GitHub mutation."""
import importlib.util
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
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
        failure = {"head_sha": "a"*40, "head_branch": "main", "event": "push", "id": 3,
                   "status": "completed", "conclusion": "failure"}
        with patch.object(release, "checked_api", return_value={"workflow_runs": [failure]}):
            with self.assertRaises(RuntimeError):
                release.wait_for_checks("owner/repo", "a"*40)

    def test_exact_successful_checks_only(self):
        good = {"head_sha": "a"*40, "head_branch": "main", "event": "push", "id": 5,
                "status": "completed", "conclusion": "success"}
        with patch.object(release, "checked_api", return_value={"workflow_runs": [good]}) as api:
            release.wait_for_checks("owner/repo", "a"*40)
            self.assertEqual(api.call_count, 3)

    def test_tag_is_commit_specific_and_repeatable(self):
        a, b = "a"*40, "b"*40
        self.assertEqual(release.release_tag(a), release.release_tag(a))
        self.assertNotEqual(release.release_tag(a), release.release_tag(b))
        self.assertTrue(release.release_tag(a).endswith("preview.g" + a))
        for invalid in ("a"*39, "A"*40, "main", "../tag"):
            with self.assertRaises(ValueError):
                release.release_tag(invalid)

    def test_new_release_targets_exact_sha_even_if_main_advanced(self):
        sha = "a"*40
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = self.fixtures(Path(tmp))
            release.prepare(source, dest)
            env = {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_SHA": sha,
                   "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"}
            missing = CompletedProcess([], 1, "", "HTTP 404")
            ok = CompletedProcess([], 0, "", "")
            for status in ("identical", "ahead", "diverged", "behind"):
                with self.subTest(status=status), patch.dict(os.environ, env), \
                     patch.object(release, "gh", side_effect=[missing, missing, ok, ok]) as gh, \
                     patch.object(release, "wait_for_checks") as checks, \
                     patch.object(release, "checked_api", return_value={
                         "status": status, "merge_base_commit": {"sha": sha}}):
                    if status in {"diverged", "behind"}:
                        with self.assertRaises(RuntimeError):
                            release.publish(dest)
                        self.assertEqual(gh.call_count, 2)
                        continue
                    release.publish(dest)
                    checks.assert_called_once_with("owner/repo", sha)
                    create, edit = [c.args for c in gh.call_args_list[2:]]
                    self.assertEqual(create[:3], ("release", "create", release.release_tag(sha)))
                    self.assertEqual(create[create.index("--target")+1], sha)
                    self.assertIn("--draft", create)
                    self.assertIn("--prerelease", create)
                    self.assertIn("--latest=false", edit)
                    for name in ("Axon-windows-x64.exe", "Axon-macos-arm64.dmg", "SHA256SUMS.txt"):
                        self.assertIn(str(dest / name), create)

    def test_existing_preview_preserved_and_conflicts_fail_closed(self):
        sha = "a"*40
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = self.fixtures(Path(tmp))
            release.prepare(source, dest)
            env = {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_SHA": sha,
                   "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"}
            info = {"isDraft": False, "isPrerelease": True,
                    "assets": [{"name": x} for x in
                               ("Axon-windows-x64.exe", "Axon-macos-arm64.dmg", "SHA256SUMS.txt")]}
            for change, target, valid in (({}, sha, True), ({}, "b"*40, False),
                                           ({"isDraft": True}, sha, False),
                                           ({"isPrerelease": False}, sha, False),
                                           ({"assets": []}, sha, False)):
                with self.subTest(change=change, target=target), patch.dict(os.environ, env), \
                     patch.object(release, "gh", return_value=CompletedProcess([], 0, json.dumps(info | change), "")) as gh, \
                     patch.object(release, "checked_api", return_value={"object": {"type": "commit", "sha": target}}):
                    if valid:
                        release.publish(dest)
                    else:
                        with self.assertRaises(RuntimeError):
                            release.publish(dest)
                    self.assertEqual(gh.call_count, 1)

    def test_unrelated_tag_or_lookup_error_never_publishes(self):
        sha = "a"*40
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = self.fixtures(Path(tmp))
            release.prepare(source, dest)
            env = {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_SHA": sha,
                   "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"}
            for ref in (CompletedProcess([], 0, "{}", ""), CompletedProcess([], 1, "", "HTTP 403")):
                with patch.dict(os.environ, env), patch.object(release, "gh", side_effect=[
                    CompletedProcess([], 1, "", "release not found"), ref]) as gh:
                    with self.assertRaises(RuntimeError):
                        release.publish(dest)
                    self.assertEqual(gh.call_count, 2)

    def test_wrong_commit_branch_or_event_does_not_satisfy_gate(self):
        good = {"head_sha": "a"*40, "head_branch": "main", "event": "push",
                "id": 5, "status": "completed", "conclusion": "success"}
        for invalid in ({"head_sha": "b"*40}, {"head_branch": "test"}, {"event": "pull_request"}):
            with patch.object(release, "checked_api", return_value={"workflow_runs": [good | invalid]}), \
                 patch.object(release.time, "monotonic", side_effect=[0, 1600]):
                with self.assertRaises(TimeoutError):
                    release.wait_for_checks("owner/repo", "a"*40)

    def test_decoupled_platform_previews_use_isolated_tags_and_assets(self):
        sha = "a"*40
        for platform, expected_prefix, expected_file in (
            ("windows-x64", "windows-v", "Axon-windows-x64.exe"),
            ("macos-arm64", "macos-v", "Axon-macos-arm64.dmg"),
        ):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as tmp:
                source, dest = self.fixtures(Path(tmp))
                release.prepare(source, dest, platform)
                self.assertEqual({p.name for p in dest.iterdir()}, {expected_file, "SHA256SUMS.txt"})
                tag = release.release_tag(sha, platform)
                self.assertTrue(tag.startswith(expected_prefix))
                env = {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_SHA": sha,
                       "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"}
                missing = CompletedProcess([], 1, "", "HTTP 404")
                ok = CompletedProcess([], 0, "", "")
                with patch.dict(os.environ, env), \
                     patch.object(release, "gh", side_effect=[missing, missing, ok, ok]) as gh, \
                     patch.object(release, "wait_for_checks") as checks, \
                     patch.object(release, "checked_api", return_value={
                         "status": "identical", "merge_base_commit": {"sha": sha}}):
                    release.publish(dest, platform)
                    checks.assert_called_once_with("owner/repo", sha, platform)
                    create = gh.call_args_list[2].args
                    self.assertEqual(create[:3], ("release", "create", tag))
                    self.assertIn(str(dest / expected_file), create)


if __name__ == "__main__":
    unittest.main()
