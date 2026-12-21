"""Offline checks of the signing prerequisites (no production keys)."""
import base64
import importlib.util
import json
import tempfile
import shutil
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

    def test_release_version_matches_manifests(self):
        version = prepare.release_version()
        self.assertEqual(version, json.loads((ROOT / "src-tauri/tauri.conf.json").read_text())["version"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("src-tauri/tauri.conf.json", "src-tauri/Cargo.toml", "package.json", "package-lock.json"):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)
            self.assertEqual(prepare.release_version(root), version)
            package = root / "package.json"
            value = json.loads(package.read_text())
            value["version"] = "999.0.0"
            package.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "versions must match"):
                prepare.release_version(root)

    def test_updater_progress_keeps_verification_and_shutdown_order(self):
        source = (ROOT / "src-tauri/src/updater.rs").read_text()
        self.assertIn("pub fn update_progress", source)
        self.assertIn("!crate::local_main(&window) || !enabled()", source)
        self.assertLess(source.index("candidate.download("), source.index("::sidecar::Backend>().stop()"))
        self.assertLess(source.index("::sidecar::Backend>().stop()"), source.index("candidate.install(bytes)"))
        self.assertIn("pending.phase(InstallPhase::DownloadFailed)", source)
        self.assertIn("held.take()", source)
        self.assertIn("pending.phase(InstallPhase::InstallFailed)", source)

    def test_update_status_is_local_read_only_without_network(self):
        source = (ROOT / "src-tauri/src/updater.rs").read_text()
        command = source.split("pub fn update_status", 1)[1].split("#[tauri::command]", 1)[0]
        self.assertIn("!crate::local_main(&window)", command)
        self.assertIn("enabled: enabled()", command)
        self.assertIn("version: None", command)
        self.assertNotIn("updater_builder", command)
        self.assertNotIn("UpdaterExt", command)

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

    def test_signing_and_verification_jobs_cannot_publish(self):
        text = (ROOT / ".github/workflows/signed-desktop.yml").read_text()
        upstream, publisher = text.split("\n  publish-stable:", 1)
        self.assertIn("environment: desktop-signing", upstream)
        self.assertIn("contents: read", upstream)
        self.assertNotIn("contents: write", upstream)
        self.assertIn("github.ref == 'refs/heads/main'", upstream)
        self.assertEqual(text.count("contents: write"), 1)
        self.assertIn("needs: [verify, native-upgrade]", publisher)
        self.assertIn("vars.AXON_STABLE_RELEASE_ENABLED == '1'", publisher)
        self.assertIn("vars.AXON_NATIVE_UPDATER_ACCEPTED == '1'", publisher)
        self.assertNotIn("secrets.TAURI_SIGNING_PRIVATE_KEY", publisher)
        self.assertIn("github.ref == 'refs/heads/main'", publisher)
        fixture = (ROOT / ".github/workflows/phase14-native-upgrade.yml").read_text()
        self.assertIn("branches: [phase14-validation]", fixture)
        self.assertIn("contents: read", fixture)
        self.assertNotIn("contents: write", fixture)
        self.assertNotIn("secrets.", fixture)
        self.assertNotIn("desktop-signing", fixture)


if __name__ == "__main__":
    unittest.main()
