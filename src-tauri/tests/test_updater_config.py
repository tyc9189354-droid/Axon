"""Offline checks of the signing prerequisites (no production keys)."""
import base64
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("prepare_signed_updater", ROOT / "scripts/prepare_signed_updater.py")
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class UpdateConfigTests(unittest.TestCase):
    def test_reject_malformed_public_key(self):
        for value in ("", "invalid", base64.b64encode(b"private key").decode()):
            with self.subTest(value=value), self.assertRaises(ValueError):
                prepare.public_key(value)

    def test_parse_test_public_key_shape(self):
        raw = b"untrusted comment: minisign public key: test\n" + base64.b64encode(b"Ed" + bytes(40)) + b"\n"
        key = base64.b64encode(raw).decode()
        self.assertEqual(prepare.public_key(key), key)

    def test_unsigned_preview_has_no_updater_config(self):
        for config in ("tauri.conf.json", "tauri.installer.conf.json"):
            content = json.loads((ROOT / "src-tauri" / config).read_text())
            self.assertNotIn("updater", content.get("plugins", {}))
            self.assertFalse(content["bundle"].get("createUpdaterArtifacts", False))
        self.assertEqual(prepare.ENDPOINT, "https://github.com/tyc9189354-droid/Axon/releases/latest/download/latest.json")

    def test_signed_workflow_builds_update_enabled_macos_app_and_checks_bundle(self):
        text = (ROOT / ".github/workflows/signed-desktop.yml").read_text()
        self.assertIn("bundle: 'app,dmg'", text)
        self.assertIn("bundle: nsis", text)
        check = "python scripts/signed_release.py src-tauri/target/release/bundle --check-bundle ${{ matrix.arch }}"
        self.assertIn(check, text)
        self.assertLess(text.index("Build signed update candidates"), text.index(check))
        self.assertLess(text.index(check), text.index("Upload signed candidates"))

    def test_minisign_uses_pinned_runner_and_fails_closed_on_install_failure(self):
        for name in ("signed-desktop.yml", "updater-signature-check.yml"):
            text = (ROOT / ".github/workflows" / name).read_text()
            with self.subTest(workflow=name):
                self.assertIn("runs-on: ubuntu-24.04", text)
                self.assertIn("Dir::Etc::sourcelist=/etc/apt/sources.list.d/ubuntu.sources", text)
                self.assertIn("Dir::Etc::sourceparts=-", text)
                self.assertIn("APT::Update::Error-Mode=any update", text)
                self.assertIn("command -v minisign", text)
                self.assertNotIn("apt-get update &&", text)

    def test_signing_workflow_cannot_publish(self):
        text = (ROOT / ".github/workflows/signed-desktop.yml").read_text()
        self.assertIn("environment: desktop-signing", text)
        self.assertIn("contents: read", text)
        self.assertNotIn("contents: write", text)
        self.assertIn("github.ref == 'refs/heads/main'", text)


if __name__ == "__main__":
    unittest.main()
