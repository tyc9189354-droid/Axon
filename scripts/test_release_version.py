"""Version bump unit and real local Git tag collision tests."""
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import release_version as rv


class ReleaseVersionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        for name in rv.FILES:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(rv.ROOT / name, path)
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Axon version tests", "-c", "user.email=axon-test@example.invalid",
                 "commit", "-qm", "fixture")
        self.current = rv.checked_version(self.root)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args],
                              check=True, capture_output=True, text=True, timeout=15).stdout

    def snapshot(self):
        return {name: (self.root / name).read_bytes() for name in rv.FILES}

    def test_successors_and_nsis_bounds(self):
        self.assertEqual(rv.next_version("3.7.9"), "3.7.10")
        self.assertEqual(rv.next_version("3.7.9", "minor"), "3.8.0")
        self.assertEqual(rv.next_version("3.7.9", "major"), "4.0.0")
        self.assertEqual(rv.parse_version("65535.0.0"), (65535, 0, 0))
        for value in ("1.2", "v1.2.3", "01.2.3", "1.2.3-preview", "1.2.3+build", "1.2.65536",
                      "1.2.-1", "1.2.٣", "1.2.3\n", "", "0.999999999999999999999999.0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                rv.parse_version(value)
        with self.assertRaises(ValueError):
            rv.next_version("1.2.65535")
        with self.assertRaises(ValueError):
            rv.next_version("1.2.3", "other")

    def test_bump_preserves_non_version_metadata_and_leaves_git_history_unchanged(self):
        target = rv.next_version(self.current)
        old = self.snapshot()
        identifier = json.loads(old["src-tauri/tauri.conf.json"])["identifier"]
        commit = self.git("rev-parse", "HEAD")
        self.assertEqual(rv.bump(self.root, target), target)
        self.assertEqual(rv.checked_version(self.root), target)
        changes = self.snapshot()
        for name, before in old.items():
            with self.subTest(name=name):
                # The exact old and new texts are kept except the five version
                # substitutions. Inverse rewrite restores byte-for-byte input.
                after = changes[name]
                self.assertNotEqual(after, before)
                self.assertEqual(rv._rewrite(name, after.decode(), target, self.current).encode(), before)
        self.assertEqual(json.loads(changes["src-tauri/tauri.conf.json"])["identifier"], identifier)
        self.assertEqual(self.git("rev-parse", "HEAD"), commit)
        self.assertEqual(self.git("tag", "--list"), "")
        self.assertEqual(set(self.git("diff", "--name-only").splitlines()), set(rv.FILES))

    def test_reject_same_or_lower_version_without_mutation(self):
        original = self.snapshot()
        for target in (self.current, "0.0.0", "0.2.1-rc.1", "999999.0.0"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                rv.bump(self.root, target)
            self.assertEqual(self.snapshot(), original)

    def test_reject_local_tag_collision_without_mutation(self):
        target = rv.next_version(self.current)
        self.git("tag", "v" + target)
        original = self.snapshot()
        with self.assertRaisesRegex(ValueError, "already exists"):
            rv.bump(self.root, target)
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(self.git("tag", "--list").strip(), "v" + target)

    def test_reject_older_than_stable_local_tag_but_allow_preview_tag(self):
        target = rv.next_version(self.current)
        self.git("tag", "v" + rv.next_version(target))
        original = self.snapshot()
        with self.assertRaisesRegex(ValueError, "older than"):
            rv.bump(self.root, target)
        self.assertEqual(self.snapshot(), original)
        self.git("tag", "-d", "v" + rv.next_version(target))
        self.git("tag", "v" + target + "-preview.g123")
        self.assertEqual(rv.bump(self.root, target), target)

    def test_reject_unsynchronized_version_without_mutation(self):
        path = self.root / "package.json"
        value = json.loads(path.read_text())
        value["version"] = "999.0.0"
        path.write_text(json.dumps(value, indent=2) + "\n")
        corrupt = self.snapshot()
        with self.assertRaisesRegex(ValueError, "versions must match"):
            rv.bump(self.root, rv.next_version(self.current))
        self.assertEqual(self.snapshot(), corrupt)

    def test_reject_duplicate_json_key_before_writing(self):
        path = self.root / "package.json"
        text = path.read_text()
        path.write_text(text.replace("{\n", '{\n  "name": "duplicate",\n', 1))
        original = self.snapshot()
        with self.assertRaisesRegex(ValueError, "Duplicate JSON metadata key"):
            rv.bump(self.root, rv.next_version(self.current))
        self.assertEqual(self.snapshot(), original)

    def test_does_not_bump_dependency_versions_equal_to_app_version(self):
        path = self.root / "package-lock.json"
        lock = json.loads(path.read_text())
        lock["packages"]["node_modules/fixture"] = {"version": self.current}
        path.write_text(json.dumps(lock, indent=2) + "\n")
        cargo = self.root / "src-tauri/Cargo.toml"
        cargo.write_text(cargo.read_text() + f'\n[dependencies.fixture]\nversion = "{self.current}"\n')
        target = rv.next_version(self.current)
        rv.bump(self.root, target)
        self.assertEqual(json.loads(path.read_text())["packages"]["node_modules/fixture"]["version"], self.current)
        self.assertIn(f'[dependencies.fixture]\nversion = "{self.current}"', cargo.read_text())

    def test_partial_write_is_rolled_back(self):
        target = rv.next_version(self.current)
        original = self.snapshot()
        real_write = rv._atomic_write

        def fail_second(path, data):
            if path.name == "package-lock.json":
                raise OSError("simulated metadata write failure")
            real_write(path, data)

        with patch.object(rv, "_atomic_write", side_effect=fail_second):
            with self.assertRaisesRegex(OSError, "simulated"):
                rv.bump(self.root, target)
        self.assertEqual(self.snapshot(), original)

    def test_json_whitespace_change_refused_before_writing(self):
        path = self.root / "package-lock.json"
        path.write_text(json.dumps(json.loads(path.read_text())))
        original = self.snapshot()
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            rv.bump(self.root, rv.next_version(self.current))
        self.assertEqual(self.snapshot(), original)


if __name__ == "__main__":
    unittest.main()
