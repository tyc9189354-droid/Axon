"""Ephemeral real Tauri signatures checked independently with minisign."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from signed_release import check_packaged_bundle, stage, verify_signature
from unittest.mock import patch
import windows_release

ROOT = Path(__file__).resolve().parents[1]
CLI = ["node", str(ROOT / "node_modules/@tauri-apps/cli/tauri.js"), "signer"]


class BundleLayoutTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def create(self, name, contents=b"nonempty fixture"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def test_complete_macos_bundle(self):
        self.create("dmg/Axon.dmg")
        self.create("macos/Axon.app.tar.gz")
        self.create("macos/Axon.app.tar.gz.sig")
        check_packaged_bundle(self.root, "macos-arm64")

    def test_reject_dmg_only_and_missing_or_empty_signature(self):
        self.create("dmg/Axon.dmg")
        with self.assertRaisesRegex(ValueError, "app.tar.gz"):
            check_packaged_bundle(self.root, "macos-arm64")
        self.create("macos/Axon.app.tar.gz")
        with self.assertRaisesRegex(ValueError, "signature"):
            check_packaged_bundle(self.root, "macos-arm64")
        self.create("macos/Axon.app.tar.gz.sig", b"")
        with self.assertRaisesRegex(ValueError, "signature"):
            check_packaged_bundle(self.root, "macos-arm64")

    def test_reject_missing_dmg_and_duplicate_archive(self):
        self.create("macos/Axon.app.tar.gz")
        self.create("macos/Axon.app.tar.gz.sig")
        with self.assertRaisesRegex(ValueError, "dmg"):
            check_packaged_bundle(self.root, "macos-arm64")
        self.create("dmg/Axon.dmg")
        self.create("macos/Other.app.tar.gz")
        with self.assertRaisesRegex(ValueError, "exactly one"):
            check_packaged_bundle(self.root, "macos-arm64")

    def test_windows_requires_installer_and_adjacent_signature(self):
        self.create("nsis/setup.exe", b"")
        with self.assertRaisesRegex(ValueError, "Empty candidate"):
            check_packaged_bundle(self.root, "windows-x64")
        self.create("nsis/setup.exe")
        self.create("nsis/other.exe.sig")
        with self.assertRaisesRegex(ValueError, "signature"):
            check_packaged_bundle(self.root, "windows-x64")
        self.create("nsis/setup.exe.sig")
        check_packaged_bundle(self.root, "windows-x64")


class SignedReleaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("minisign"):
            raise RuntimeError("minisign is required for the signed release integration test")
        cls.temp = tempfile.TemporaryDirectory(prefix="axon-test-only-")
        cls.root = Path(cls.temp.name)
        cls.private = cls.root / "test.key"
        subprocess.run(CLI + ["generate", "--ci", "-p", "", "-w", str(cls.private)],
                       check=True, capture_output=True)
        cls.public = Path(str(cls.private) + ".pub").read_text()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def sign(self, binary, version, contents=b"Axon synthetic test bytes"):
        binary.write_bytes(contents)
        subprocess.run(CLI + ["sign", "--app-version", version, str(binary)],
                       env={**os.environ, "TAURI_SIGNING_PRIVATE_KEY_PATH": str(self.private),
                            "TAURI_SIGNING_PRIVATE_KEY_PASSWORD": ""},
                       check=True, capture_output=True)
        return Path(str(binary) + ".sig")

    def test_valid_signed_bytes(self):
        binary = self.root / "valid.exe"
        sig = self.sign(binary, "0.1.1")
        self.assertEqual(verify_signature(binary, sig, self.public, "0.1.1"), sig.read_text().strip())

    def test_tampered_bytes_and_wrong_version(self):
        binary = self.root / "tamper.exe"
        sig = self.sign(binary, "0.1.0")
        with self.assertRaises(ValueError):
            verify_signature(binary, sig, self.public, "0.1.1")
        binary.write_bytes(b"tampered")
        with self.assertRaises(subprocess.CalledProcessError):
            verify_signature(binary, sig, self.public, "0.1.0")

    def test_wrong_public_key(self):
        binary = self.root / "wrong.exe"
        sig = self.sign(binary, "0.1.1")
        other = self.root / "wrong.key"
        subprocess.run(CLI + ["generate", "--ci", "-p", "", "-w", str(other)],
                       check=True, capture_output=True)
        with self.assertRaises(subprocess.CalledProcessError):
            verify_signature(binary, sig, Path(str(other) + ".pub").read_text(), "0.1.1")

    def test_windows_only_real_signature_and_tamper_rejection(self):
        bundle = self.root / "windows-bundle"
        (bundle / "nsis").mkdir(parents=True)
        exe = bundle / "nsis" / "setup.exe"
        self.sign(exe, "0.2.0", b"MZ" + b"fixture" * 300)
        dest = self.root / "win-stage"
        with patch.object(windows_release, "release_version", return_value="0.2.0"):
            windows_release.stage(bundle, dest, self.public)
            windows_release.windows_check(dest, self.public, "0.2.0")
            self.assertEqual(set(json.loads((dest / "latest.json").read_text())["platforms"]),
                             {"windows-x86_64"})
            exe.write_bytes(b"MZ" + b"tamper" * 300)
            with self.assertRaises(subprocess.CalledProcessError):
                windows_release.stage(bundle, self.root / "win-rejected", self.public)
            self.assertFalse((self.root / "win-rejected").exists())

    def test_manifest_and_rejected_modified_artifact(self):
        source = self.root / "inputs"
        win, mac = source / "signed-candidate-windows-x64", source / "signed-candidate-macos-arm64"
        win.mkdir(parents=True)
        mac.mkdir()
        exe, archive = win / "setup.exe", mac / "Axon.app.tar.gz"
        self.sign(exe, "0.1.1")
        self.sign(archive, "0.1.1")
        (mac / "Axon.dmg").write_bytes(b"synthetic dmg; packaging verified separately")
        dest = self.root / "verified"
        stage(source, dest, self.public, "0.1.1")
        data = json.loads((dest / "latest.json").read_text())
        self.assertEqual(data["version"], "0.1.1")
        self.assertEqual(set(data["platforms"]), {"windows-x86_64", "darwin-aarch64"})
        self.assertTrue(data["platforms"]["windows-x86_64"]["url"].endswith("/v0.1.1/Axon-windows-x64.exe"))
        archive.write_bytes(b"tampered")
        rejected = self.root / "rejected"
        with self.assertRaises(subprocess.CalledProcessError):
            stage(source, rejected, self.public, "0.1.1")
        self.assertFalse(rejected.exists())
        archive.unlink()
        with self.assertRaisesRegex(ValueError, "app.tar.gz"):
            stage(source, rejected, self.public, "0.1.1")
        self.assertFalse(rejected.exists())


if __name__ == "__main__":
    unittest.main()
