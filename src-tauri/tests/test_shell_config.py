"""Phase 1 static shell checks (not a native runtime/build test)."""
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

    def test_local_capability_has_no_native_privileges(self):
        self.assertFalse(self.conf["app"]["withGlobalTauri"])
        self.assertEqual(self.conf["app"]["security"]["capabilities"], ["main"])
        self.assertEqual(self.cap["identifier"], "main")
        self.assertEqual(self.cap["windows"], ["main"])
        self.assertTrue(self.cap["local"])
        self.assertEqual(self.cap["permissions"], [])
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
        self.assertEqual(directives["connect-src"], ["'self'"])
        self.assertEqual(directives["object-src"], ["'none'"])
        self.assertEqual(directives["frame-src"], ["'none'"])
        self.assertNotIn("http://localhost:1420", csp)
        self.assertNotIn("'unsafe-eval'", csp)

    def test_no_shell_plugins(self):
        manifest = tomllib.loads((ROOT / "Cargo.toml").read_text())
        self.assertEqual(set(manifest["dependencies"]), {"tauri"})
        self.assertEqual(set(manifest["build-dependencies"]), {"tauri-build"})
        self.assertEqual(manifest["dependencies"]["tauri"]["features"], [])
        self.assertEqual(manifest["package"]["version"], self.conf["version"])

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
