"""Offline stable publisher tests; cryptographic signer integration is separate."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import stable_release as stable

SHA = "1" * 40
TAG = "v0.2.0"
VERSION = TAG[1:]
REPO = stable.REPOSITORY
ENV = {
    "GITHUB_REPOSITORY": REPO,
    "GITHUB_SHA": SHA,
    "GITHUB_REF": "refs/heads/main",
    "GITHUB_EVENT_NAME": "push",
    "GITHUB_RUN_ID": "42",
    "GITHUB_RUN_ATTEMPT": "1",
    "AXON_STABLE_RELEASE_ENABLED": "1",
    "AXON_NATIVE_UPDATER_ACCEPTED": "1",
    "AXON_UPDATER_PUBLIC_KEY": "synthetic-key",
}


class StableArtifactsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.windows = stable.PLATFORMS["windows-x86_64"]
        self.mac = stable.PLATFORMS["darwin-aarch64"]
        (self.path / self.windows).write_bytes(b"MZ" + b"\0" * 1100)
        (self.path / self.mac).write_bytes(b"\x1f\x8b" + b"\0" * 1100)
        (self.path / stable.DMG).write_bytes(b"\0" * 800 + b"koly" + b"\0" * 508)
        for name in stable.PLATFORMS.values():
            (self.path / (name + ".sig")).write_text("signature")
        self.manifest = {"version": VERSION, "platforms": {
            platform: {"url": f"{stable.RELEASE}{TAG}/{name}", "signature": "signature"}
            for platform, name in stable.PLATFORMS.items()
        }}
        self.write_manifest()
        check = patch.object(stable, "verify_signature", return_value="signature")
        self.verify = check.start()
        self.addCleanup(check.stop)

    def checksums(self):
        files = sorted(stable.FILES - {"SHA256SUMS.txt"})
        text = "".join(f"{stable.digest(self.path / name)}  {name}\n" for name in files)
        (self.path / "SHA256SUMS.txt").write_text(text, encoding="ascii")

    def write_manifest(self):
        (self.path / "latest.json").write_text(json.dumps(self.manifest))
        self.checksums()

    def verify_assets(self):
        return stable.check(self.path, "key", VERSION)

    def test_valid_final_assets(self):
        hashes = self.verify_assets()
        self.assertEqual(set(hashes), stable.FILES)
        self.assertEqual(self.verify.call_count, 2)

    def test_missing_extra_and_symlink_rejected(self):
        extra = self.path / "extra"
        extra.write_text("unexpected")
        with self.assertRaisesRegex(ValueError, "exact"):
            self.verify_assets()
        extra.unlink()
        (self.path / "latest.json").unlink()
        with self.assertRaisesRegex(ValueError, "exact"):
            self.verify_assets()

    def test_tamper_checksum_rejected(self):
        with (self.path / self.windows).open("ab") as file:
            file.write(b"tampered")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.verify_assets()

    def test_wrong_url_even_with_correct_checksum_rejected(self):
        self.manifest["platforms"]["windows-x86_64"]["url"] = "https://example.invalid/axon.exe"
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "URL/signature"):
            self.verify_assets()

    def test_wrong_version_and_duplicate_json_fields_rejected(self):
        self.manifest["version"] = "0.2.1"
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "version/platform"):
            self.verify_assets()
        (self.path / "latest.json").write_text('{"version":"0.2.1","version":"0.2.0","platforms":{}}')
        self.checksums()
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.verify_assets()

    def test_bad_signature_never_accepted(self):
        self.verify.side_effect = subprocess.CalledProcessError(1, "minisign")
        with self.assertRaises(subprocess.CalledProcessError):
            self.verify_assets()


class ReleaseVersionTests(unittest.TestCase):
    def test_first_and_incremented_versions(self):
        stable.next_version(None, "0.2.0")
        for version in ("0.2.1", "0.3.0", "1.0.0"):
            stable.next_version("0.2.0", version)

    def test_downgrade_skip_duplicate_and_unstable_rejected(self):
        for version in ("0.2.0", "0.1.99", "0.2.2", "0.3.1", "0.2.1-preview", "01.2.0"):
            with self.subTest(version=version), self.assertRaises((RuntimeError, ValueError)):
                stable.next_version("0.2.0", version)
        with self.assertRaises(RuntimeError):
            stable.next_version(None, "0.3.0")


class NativeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.run = {"head_sha": SHA, "head_branch": "main", "event": "push",
                    "path": ".github/workflows/signed-desktop.yml", "run_attempt": 1,
                    "status": "in_progress"}
        self.jobs = [{"name": name, "status": "completed", "conclusion": "success"}
                     for name in stable.REQUIRED_JOBS]

    def verify(self):
        with patch.object(stable, "checked_api", side_effect=[self.run, {"total_count": len(self.jobs), "jobs": self.jobs}]):
            stable.require_native_checks(REPO, SHA, 42, 1, "push")

    def test_all_exact_native_jobs_pass(self):
        self.verify()

    def test_native_job_failure_skipped_or_missing_blocks(self):
        for conclusion in ("failure", "skipped", "cancelled", None):
            self.jobs[0]["conclusion"] = conclusion
            with self.subTest(conclusion=conclusion), self.assertRaises(RuntimeError):
                self.verify()
        del self.jobs[0]
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_wrong_origin_sha_attempt_or_workflow_blocks(self):
        for key, value in (("head_sha", "2" * 40), ("head_branch", "other"),
                           ("event", "pull_request"), ("path", ".github/workflows/other.yml"),
                           ("run_attempt", 2)):
            with self.subTest(key=key):
                original = self.run[key]
                self.run[key] = value
                with self.assertRaises(RuntimeError):
                    self.verify()
                self.run[key] = original

    def test_publication_requires_both_owner_gates(self):
        for name in ("AXON_STABLE_RELEASE_ENABLED", "AXON_NATIVE_UPDATER_ACCEPTED"):
            with self.subTest(name=name), patch.object(stable.subprocess, "run") as run:
                with self.assertRaises(RuntimeError):
                    stable.require_context({**ENV, name: "0"})
                run.assert_not_called()


class FakeGitHub:
    """Simulate API state transitions; never use live credentials."""
    def __init__(self):
        self.sha = SHA
        self.tag_sha = None
        self.release = None
        self.assets = []
        self.expected = {name: (100, "a" * 64) for name in stable.FILES}
        self.calls = []
        self.corrupt_remote = False
        self.change_main_after_upload = False
        self.other_releases = []

    def api(self, path):
        if "git/ref/heads/main" in path:
            return {"object": {"type": "commit", "sha": self.sha}}
        if "releases?per_page" in path:
            return self.other_releases + ([self.release] if self.release is not None else [])
        if "assets?per_page" in path:
            return self.assets
        raise AssertionError(path)

    def optional(self, path):
        if "git/ref/tags/" in path:
            return None if self.tag_sha is None else {"object": {"type": "commit", "sha": self.tag_sha}}
        if "releases/tags/" in path:
            return self.release
        if "releases/latest" in path:
            published = [r for r in self.other_releases + ([self.release] if self.release is not None else [])
                         if r["draft"] is False and r["prerelease"] is False]
            return max(published, key=lambda r: stable.version_tuple(r["tag_name"][1:]), default=None)
        raise AssertionError(path)

    def gh(self, *args):
        self.calls.append(args)
        if args[:3] == ("api", "--method", "POST"):
            self.tag_sha = SHA
        elif args[:2] == ("release", "create"):
            self.release = {"id": 10, "tag_name": TAG, "draft": True, "prerelease": False}
        elif args[:2] == ("release", "upload"):
            self.assets = [{"name": name, "size": size, "state": "uploaded",
                            "digest": "sha256:" + sha256}
                           for name, (size, sha256) in self.expected.items()]
            if self.corrupt_remote:
                self.assets[0]["digest"] = None
            if self.change_main_after_upload:
                self.sha = "2" * 40
        elif args[:2] == ("release", "edit"):
            self.release["draft"] = False
        else:
            raise AssertionError(args)


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGitHub()
        replacements = {
            "require_context": lambda env: (REPO, SHA, 42, 1),
            "release_version": lambda: VERSION,
            "check": lambda *args: self.fake.expected,
            "wait_for_checks": lambda *args: None,
            "require_native_checks": lambda *args: None,
            "gh": self.fake.gh,
            "optional_api": self.fake.optional,
            "checked_api": self.fake.api,
        }
        for name, replacement in replacements.items():
            patcher = patch.object(stable, name, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def publish(self):
        stable.publish(Path("fixture"), ENV)

    def test_draft_then_uploaded_digest_verification_then_publish(self):
        self.publish()
        self.assertEqual([call[:2] for call in self.fake.calls], [
            ("api", "--method"), ("release", "create"), ("release", "upload"), ("release", "edit")])
        self.assertFalse(self.fake.release["draft"])
        self.assertNotIn("--clobber", self.fake.calls[2])
        self.fake.calls.clear()
        self.publish()
        self.assertEqual(self.fake.calls, [])  # immutable retry

    def test_remote_missing_digest_leaves_unpublished_draft(self):
        self.fake.corrupt_remote = True
        with self.assertRaisesRegex(RuntimeError, "byte-identical"):
            self.publish()
        self.assertTrue(self.fake.release["draft"])
        self.assertEqual(len(self.fake.calls), 3)
        with self.assertRaisesRegex(RuntimeError, "draft"):
            self.publish()
        self.assertEqual(len(self.fake.calls), 3)

    def test_main_change_during_upload_blocks(self):
        self.fake.change_main_after_upload = True
        with self.assertRaisesRegex(RuntimeError, "Main changed"):
            self.publish()
        self.assertTrue(self.fake.release["draft"])

    def test_existing_tag_without_release_never_overwritten(self):
        self.fake.tag_sha = SHA
        with self.assertRaisesRegex(RuntimeError, "tag requires review"):
            self.publish()
        self.assertFalse(self.fake.calls)

    def test_existing_later_stable_blocks_downgrade(self):
        self.fake.other_releases = [{"id": 20, "tag_name": "v0.3.0", "draft": False, "prerelease": False}]
        with self.assertRaisesRegex(RuntimeError, "next SemVer"):
            self.publish()
        self.assertFalse(self.fake.calls)

    def test_prior_preview_preserved(self):
        preview = {"id": 20, "tag_name": "v0.1.0-preview.1", "draft": False, "prerelease": True}
        self.fake.other_releases = [preview.copy()]
        self.publish()
        self.assertEqual(self.fake.other_releases, [preview])


if __name__ == "__main__":
    unittest.main()
