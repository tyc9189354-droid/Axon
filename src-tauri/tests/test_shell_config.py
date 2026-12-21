"""Phase 4 shell contract checks; native process tests live in sidecar.rs."""
import json
from pathlib import Path
import struct
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ShellConfigTests(unittest.TestCase):
    def setUp(self):
        self.conf = json.loads((ROOT / "tauri.conf.json").read_text())
        self.cap = json.loads((ROOT / "capabilities/main.json").read_text())

    def test_frontend_contract(self):
        build = self.conf["build"]
        self.assertEqual(build["devUrl"], "http://localhost:1420")
        self.assertEqual(build["beforeDevCommand"], "npm run dev")
        self.assertEqual(build["beforeBuildCommand"], "npm run build")
        self.assertEqual(build["frontendDist"], "../dist")
        self.assertEqual(self.conf["app"]["windows"][0]["label"], "main")

    def test_local_capability_exposes_only_backend_connection(self):
        self.assertFalse(self.conf["app"]["withGlobalTauri"])
        self.assertEqual(self.conf["app"]["security"]["capabilities"], ["main"])
        self.assertEqual(self.cap["identifier"], "main")
        self.assertEqual(self.cap["windows"], ["main"])
        self.assertTrue(self.cap["local"])
        self.assertEqual(self.cap["permissions"], ["allow-backend-connection", "allow-update-status", "allow-check-update", "allow-install-update", "allow-update-progress"])
        self.assertNotIn("remote", self.cap)
        self.assertFalse(self.conf["bundle"]["active"])

    def test_production_content_security_policy(self):
        csp = self.conf["app"]["security"]["csp"]
        directives = {
            parts[0]: parts[1:]
            for part in csp.split(";")
            if (parts := part.split())
        }
        self.assertEqual(directives["script-src"], ["'self'"])
        self.assertEqual(directives["connect-src"], ["'self'", "ipc:", "http://ipc.localhost", "http://127.0.0.1:*", "ws://127.0.0.1:*"])
        self.assertEqual(directives["worker-src"], ["'self'", "blob:"])
        self.assertEqual(directives["media-src"], ["blob:"])
        self.assertEqual(directives["object-src"], ["'none'"])
        self.assertEqual(directives["frame-src"], ["'none'"])
        self.assertNotIn("http://localhost:1420", csp)
        self.assertNotIn("'unsafe-eval'", csp)

    def test_no_shell_plugins(self):
        manifest = tomllib.loads((ROOT / "Cargo.toml").read_text())
        self.assertEqual(set(manifest["dependencies"]), {"tauri", "serde", "serde_json", "getrandom", "command-group", "tauri-plugin-updater"})
        self.assertEqual(set(manifest["build-dependencies"]), {"tauri-build"})
        self.assertEqual(manifest["dependencies"]["tauri"]["features"], [])
        self.assertEqual(manifest["package"]["version"], self.conf["version"])

    def test_ipc_and_trusted_child_contract(self):
        source = (ROOT / "src/main.rs").read_text()
        build = (ROOT / "build.rs").read_text()
        sidecar = ((ROOT / "src/sidecar.rs").read_text() + (ROOT / "src/sidecar/runtime.rs").read_text())
        self.assertIn('generate_handler![backend_connection, updater::update_status, updater::check_update, updater::install_update, updater::update_progress]', source)
        self.assertIn('window.label() != "main"', source)
        self.assertIn('WindowEvent::CloseRequested', source)
        self.assertIn('RunEvent::ExitRequested', source)
        self.assertIn('commands(&["backend_connection", "update_status", "check_update", "install_update", "update_progress"])', build)
        self.assertIn('["run", "--locked", "--no-sync", "python", "-m", "app.sidecar"]', sidecar)
        self.assertIn('getrandom::getrandom', sidecar)
        self.assertIn('.kill_on_drop(true)', sidecar)
        self.assertIn('command.group_spawn()', sidecar)
        self.assertIn('Authorization: Bearer {token}', sidecar)
        self.assertIn('Stdio::null()', sidecar)
        self.assertIn('"UV_OFFLINE", "true"', sidecar)

    def test_installer_configuration_and_runtime(self):
        installer = json.loads((ROOT / "tauri.installer.conf.json").read_text())
        self.assertTrue(installer["bundle"]["active"])
        self.assertEqual(installer["bundle"]["resources"], {"installer-runtime/": "installer-runtime/"})
        self.assertEqual(installer["bundle"]["windows"]["nsis"]["installMode"], "currentUser")
        self.assertEqual(installer["bundle"]["macOS"]["signingIdentity"], "-")
        source = ((ROOT / "src/sidecar.rs").read_text() + (ROOT / "src/sidecar/runtime.rs").read_text())
        self.assertIn("packaged_command(&package, data)?", source)
        self.assertIn("packaged runtime missing", source)
        self.assertIn('env("AXON_DESKTOP_DATA_DIR", data)', source)
        self.assertIn('args(["-I", "-B", "-u"])', source)

    def test_native_icons_present_with_valid_headers(self):
        self.assertEqual(self.conf["bundle"]["icon"], ["icons/icon.png", "icons/icon.ico"])
        png = (ROOT / "icons/icon.png").read_bytes()
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(png[12:16], b"IHDR")
        self.assertEqual(struct.unpack(">II", png[16:24]), (256, 256))
        self.assertEqual(png[25], 6)  # RGBA
        ico = (ROOT / "icons/icon.ico").read_bytes()
        self.assertEqual(ico[:4], b"\x00\x00\x01\x00")
        self.assertGreater(struct.unpack("<H", ico[4:6])[0], 0)


if __name__ == "__main__":
    unittest.main()
