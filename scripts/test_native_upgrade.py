"""Offline unit guard tests for the native upgrade gate (no installers run)."""
import base64
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import verify_native_upgrade as upgrade


def test_key(byte=b"a"):
    raw = b"untrusted comment: minisign public key: TEST\n" + base64.b64encode(byte * 42) + b"\n"
    return base64.b64encode(raw).decode("ascii")


class NativeUpgradeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.key = test_key()

    def stage(self, name, version, arch=None):
        folder = self.root / name
        folder.mkdir()
        platforms, _ = upgrade.release_layout(arch)
        manifest = {"version": version, "platforms": {}}
        for platform, filename in platforms.items():
            if filename.endswith(".exe"):
                content = b"MZ" + version.encode() + b"0" * 1100
            else:
                content = b"\x1f\x8b" + version.encode() + b"0" * 100
            (folder / filename).write_bytes(content)
            sig = "synthetic-signature"
            (folder / (filename + ".sig")).write_text(sig + "\n", encoding="ascii")
            manifest["platforms"][platform] = {
                "url": upgrade.RELEASE + f"v{version}/{filename}", "signature": sig}
        if "darwin-aarch64" in platforms:
            (folder / "Axon-macos-arm64.dmg").write_bytes(b"0" * 512 + b"koly" + b"0" * 508)
        (folder / "latest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.checksum(folder)
        return folder

    def checksum(self, folder):
        (folder / "SHA256SUMS.txt").write_text("".join(
            f"{upgrade.digest(path)}  {path.name}\n" for path in sorted(folder.iterdir())
            if path.name != "SHA256SUMS.txt"), encoding="ascii")

    def pair(self, arch=None):
        old = self.stage("old", "0.1.0", arch)
        new = self.stage("new", "0.1.1", arch)
        return old, new

    def test_full_plan_authenticates_two_versions_on_both_platforms(self):
        old, new = self.pair()
        with patch("verify_native_upgrade.verify_signature") as verify:
            plan = upgrade.prepare_plan(old, new, self.key)
        self.assertEqual(verify.call_count, 4)
        self.assertEqual([call.args[-1] for call in verify.call_args_list],
                         ["0.1.0", "0.1.0", "0.1.1", "0.1.1"])
        self.assertEqual(upgrade.check_plan(plan, old, new, self.key), ("0.1.0", "0.1.1"))
        self.assertEqual(plan["kind"], upgrade.PLAN_KIND)

    def test_rehash_rejects_mutation_even_after_attacker_updates_checksum(self):
        old, new = self.pair()
        with patch("verify_native_upgrade.verify_signature"):
            plan = upgrade.prepare_plan(old, new, self.key)
        (new / "Axon-windows-x64.exe").write_bytes(b"MZ" + b"mutated" * 300)
        self.checksum(new)
        with self.assertRaisesRegex(ValueError, "differ"):
            upgrade.check_plan(plan, old, new, self.key)

    def test_reject_changed_signing_key_and_downgrade(self):
        old, new = self.pair()
        with patch("verify_native_upgrade.verify_signature"):
            plan = upgrade.prepare_plan(old, new, self.key)
        with self.assertRaisesRegex(ValueError, "Invalid upgrade"):
            upgrade.check_plan(plan, old, new, test_key(b"b"))
        with patch("verify_native_upgrade.verify_signature") as verify:
            with self.assertRaisesRegex(ValueError, "strictly newer"):
                upgrade.prepare_plan(new, old, self.key)
            with self.assertRaisesRegex(ValueError, "strictly newer"):
                upgrade.prepare_plan(new, new, self.key)
        verify.assert_not_called()

    def test_reject_wrong_url_duplicate_json_and_unexpected_asset(self):
        old, _ = self.pair()
        manifest = json.loads((old / "latest.json").read_text())
        manifest["platforms"]["windows-x86_64"]["url"] = "https://example.org/"
        (old / "latest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.checksum(old)
        with self.assertRaisesRegex(ValueError, "path/signature"):
            upgrade.inventory(old)
        (old / "latest.json").write_text('{"version":"0.1.0","version":"0.1.1"}', encoding="utf-8")
        self.checksum(old)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            upgrade.inventory(old)
        (old / "extra.exe").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "Unexpected release stage"):
            upgrade.inventory(old)

    def test_platform_plan_cannot_satisfy_stable_release_plan(self):
        old, new = self.pair("windows-x64")
        with patch("verify_native_upgrade.verify_signature") as verify:
            plan = upgrade.prepare_plan(old, new, self.key, "windows-x64")
        self.assertEqual(verify.call_count, 2)
        self.assertEqual(plan["kind"], upgrade.PLATFORM_PLAN_KIND)
        self.assertEqual(upgrade.check_plan(plan, old, new, self.key, "windows-x64"),
                         ("0.1.0", "0.1.1"))
        with self.assertRaisesRegex(ValueError, "Invalid upgrade"):
            upgrade.check_plan(plan, old, new, self.key)
        with self.assertRaisesRegex(ValueError, "Invalid upgrade"):
            upgrade.check_plan(plan, old, new, self.key, "macos-arm64")

    def test_stage_platform_from_native_bundle(self):
        stage, _ = self.pair("windows-x64")
        bundle = self.root / "bundle" / "nsis"
        bundle.mkdir(parents=True)
        (bundle / "setup.exe").write_bytes((stage / "Axon-windows-x64.exe").read_bytes())
        (bundle / "setup.exe.sig").write_text("synthetic-signature\n", encoding="ascii")
        output = self.root / "platform"
        upgrade.stage_platform(bundle.parent, "0.1.0", output, "windows-x64")
        info = upgrade.inventory(output, "windows-x64")
        self.assertEqual(info["version"], "0.1.0")
        self.assertEqual(set(info["files"]), upgrade.release_layout("windows-x64")[1])
        with self.assertRaises(FileExistsError):
            upgrade.stage_platform(bundle.parent, "0.1.0", output, "windows-x64")

    def test_native_test_cannot_run_on_local_or_self_hosted_runner(self):
        with patch.object(upgrade.sys, "platform", "win32"):
            for actions, runner in [("false", "github-hosted"), ("true", "self-hosted"), ("", "")]:
                with patch.dict(os.environ, {"GITHUB_ACTIONS": actions, "RUNNER_ENVIRONMENT": runner,
                                             "RUNNER_TEMP": str(self.root)}, clear=True):
                    with self.assertRaisesRegex(ValueError, "disposable GitHub-hosted"):
                        upgrade.hosted_root()
            with patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
                                         "RUNNER_TEMP": str(self.root)}, clear=True):
                self.assertEqual(upgrade.hosted_root(), self.root.resolve())
        with patch.object(upgrade.sys, "platform", "darwin"):
            for runner in ("github-hosted", "self-hosted"):
                with patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": runner,
                                             "RUNNER_TEMP": str(self.root)}, clear=True):
                    self.assertEqual(upgrade.hosted_root(), self.root.resolve())

    def test_archive_rejects_absolute_and_escaping_members(self):
        archive = self.root / "archive.tar.gz"
        output = self.root / "extract"
        output.mkdir()
        for member in ("/tmp/escape", "Axon.app/../../escape", "other/file"):
            with tarfile.open(archive, "w:gz") as tar:
                item = tarfile.TarInfo(member)
                item.size = 1
                tar.addfile(item, io.BytesIO(b"x"))
            with self.assertRaisesRegex(ValueError, "Unexpected updater archive"):
                upgrade.extract_mac_archive(archive, output)
        with tarfile.open(archive, "w:gz") as tar:
            item = tarfile.TarInfo("Axon.app/link")
            item.type = tarfile.SYMTYPE
            item.linkname = "../../escape"
            tar.addfile(item)
        with self.assertRaises(tarfile.FilterError):
            upgrade.extract_mac_archive(archive, output)
        self.assertFalse((self.root / "escape").exists())

    def test_archive_extracts_normal_app(self):
        archive = self.root / "archive.tar.gz"
        output = self.root / "extract"
        output.mkdir()
        with tarfile.open(archive, "w:gz") as tar:
            item = tarfile.TarInfo("Axon.app/Contents/Info.plist")
            item.size = 3
            tar.addfile(item, io.BytesIO(b"abc"))
        upgrade.extract_mac_archive(archive, output)
        self.assertEqual((output / "Axon.app/Contents/Info.plist").read_bytes(), b"abc")

    def test_report_exists_only_after_success_and_for_correct_scope(self):
        old, new = self.pair("windows-x64")
        with patch("verify_native_upgrade.verify_signature"):
            plan = upgrade.prepare_plan(old, new, self.key, "windows-x64")
        plan_file = self.root / "plan.json"
        upgrade.write_json(plan_file, plan)
        report = self.root / "report.json"
        with patch("verify_native_upgrade.hosted_root", return_value=self.root), \
             patch("verify_native_upgrade.current_platform", return_value="windows-x64"), \
             patch("verify_native_upgrade.shutil.which", return_value=None), \
             patch("verify_native_upgrade.exercise_upgrade", side_effect=RuntimeError("lost fixture")):
            with self.assertRaises(RuntimeError):
                upgrade.native_test(old, new, plan_file, self.key, report, "windows-x64")
        self.assertFalse(report.exists())
        with patch("verify_native_upgrade.hosted_root", return_value=self.root), \
             patch("verify_native_upgrade.current_platform", return_value="windows-x64"), \
             patch("verify_native_upgrade.shutil.which", return_value=None), \
             patch("verify_native_upgrade.exercise_upgrade") as exercise, \
             patch("builtins.print"):
            upgrade.native_test(old, new, plan_file, self.key, report, "windows-x64")
            exercise.assert_called_once()
        data = json.loads(report.read_text())
        self.assertEqual(data["kind"], "ephemeral-platform-upgrade-v1")
        self.assertTrue(data["passed"])
        self.assertEqual(data["plan_sha256"], upgrade.digest(plan_file))


if __name__ == "__main__":
    unittest.main()
