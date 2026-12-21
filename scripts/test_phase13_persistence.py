"""Offline acceptance harness guard tests; not a native updater test."""
import json
import os
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from smoke_installer_runtime import (
    audit_snapshot, check_preserved_state, isolated_environment, runtime_paths,
)


class PersistenceSmokeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = {
            "thread_id": "synthetic-fixture", "status": "completed",
            "mode": "gemini_only", "messages": [{"role": "user", "content": "fixture"}],
            "artifacts": [{"rel_path": "documents/fixture.md"}],
            "final_answer": "done", "seq_id": 1,
        }
        self.keys = {
            "initialized": True, "completed": True,
            "remote_public_key": "synthetic-remote", "github_public_key": "synthetic-github",
        }

    def test_environment_is_disposable_and_filters_secrets(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake", "TAURI_SIGNING_PRIVATE_KEY": "fake",
                                     "GH_TOKEN": "fake", "HTTPS_PROXY": "fake",
                                     "AXON_EMBED_ALLOW_DOWNLOAD": "1", "HOME": "not-the-fixture"}):
            env = isolated_environment(self.root, "synthetic-token")
        for name in ("GEMINI_API_KEY", "TAURI_SIGNING_PRIVATE_KEY", "GH_TOKEN", "HTTPS_PROXY"):
            self.assertNotIn(name, env)
        self.assertEqual(env["AXON_EMBED_ALLOW_DOWNLOAD"], "0")
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["PATH"], "")
        for name in ("HOME", "APPDATA", "LOCALAPPDATA", "USERPROFILE"):
            self.assertEqual(env[name], str(self.root))

    def test_manifest_requires_native_layout_and_no_parent_escape(self):
        manifest = self.root / "manifest.json"
        for path in ("../outside", "python/../../outside", "not-python/runner", str(self.root / "outside")):
            with self.subTest(path=path):
                manifest.write_text(json.dumps({"format": 1, "python": path}), encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    runtime_paths(self.root)
        manifest.write_text(json.dumps({"format": 1, "python": "python/bin/python"}), encoding="utf-8")
        self.assertEqual(runtime_paths(self.root), (self.root / "python/bin/python", self.root / "bootstrap.py"))

    def test_checkpoint_loss_rejected(self):
        check_preserved_state(self.state, dict(self.state), self.keys, dict(self.keys))
        for key in self.state:
            with self.subTest(key=key):
                changed = dict(self.state)
                del changed[key]
                with self.assertRaises(RuntimeError):
                    check_preserved_state(self.state, changed, self.keys, self.keys)

    def test_ssh_key_rotation_or_completion_loss_rejected(self):
        for key, value in (("initialized", False), ("completed", False),
                           ("remote_public_key", "changed"), ("github_public_key", "changed")):
            with self.subTest(key=key):
                changed = {**self.keys, key: value}
                with self.assertRaises(RuntimeError):
                    check_preserved_state(self.state, self.state, self.keys, changed)

    def test_audit_snapshot_closes_database_handle(self):
        database = self.root / "fixture.sqlite"
        db = sqlite3.connect(database)
        db.execute("CREATE TABLE axon_audit (id, thread_id, event, outcome)")
        db.execute("INSERT INTO axon_audit VALUES (1, 'fixture', 'reader', 'completed')")
        db.commit()
        db.close()
        with patch("smoke_installer_runtime.sqlite3.connect", wraps=sqlite3.connect) as connect:
            self.assertEqual(audit_snapshot(database), ((1, "fixture", "reader", "completed"),))
            connect.assert_called_once_with(database)
        # Windows disallows unlinking SQLite files with live handles.
        database.unlink()
        self.assertFalse(database.exists())

    def test_missing_database_is_not_created(self):
        database = self.root / "missing.sqlite"
        with self.assertRaises(RuntimeError):
            audit_snapshot(database)
        self.assertFalse(database.exists())


if __name__ == "__main__":
    unittest.main()
