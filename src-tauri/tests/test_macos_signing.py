"""Offline tests of macOS signing selection and fail-closed verification."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/macos_signing.py"
spec = importlib.util.spec_from_file_location("macos_signing", SCRIPT)
signing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(signing)


class MacOSSigningTests(unittest.TestCase):
    def fixture(self, runtime):
        runtime.mkdir(parents=True)
        interpreter = runtime / "python"
        interpreter.write_bytes(bytes.fromhex("cffaedfe") + b"test")
        library = runtime / "library.so"
        library.write_bytes(bytes.fromhex("cafebabe") + b"test")
        (runtime / "Example.class").write_bytes(bytes.fromhex("cafebabe") + b"class")
        (runtime / "hello.py").write_text("pass")
        (runtime / "manifest.json").write_text(json.dumps({"python": "python"}))
        return interpreter, library

    @staticmethod
    def file_type(args, **kwargs):
        return {
            "python": "Mach-O 64-bit executable arm64",
            "library.so": "Mach-O universal binary with dynamically linked shared library",
            "Example.class": "compiled Java class data",
        }[Path(args[-1]).name]

    def test_signs_native_runtime_not_java_or_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp).resolve() / "runtime"
            interpreter, library = self.fixture(runtime)
            with patch.object(signing.subprocess, "check_output", side_effect=self.file_type), \
                 patch.object(signing.subprocess, "run") as run:
                signing.sign_runtime(runtime)
            self.assertEqual({c.args[0][-1] for c in run.call_args_list},
                             {str(interpreter), str(library)})
            for c in run.call_args_list:
                self.assertIn("--sign", c.args[0])
                self.assertTrue(c.kwargs["check"])

    def test_missing_interpreter_blocks_signing(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp).resolve() / "runtime"
            interpreter, _ = self.fixture(runtime)
            interpreter.write_bytes(b"not a native executable")
            with patch.object(signing.subprocess, "check_output", side_effect=self.file_type), \
                 patch.object(signing.subprocess, "run") as run:
                with self.assertRaises(RuntimeError):
                    signing.sign_runtime(runtime)
            run.assert_not_called()

    def test_verifies_final_bundle_and_individual_runtime_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp).resolve() / "Axon.app"
            interpreter, library = self.fixture(app / "Contents/Resources/installer-runtime")
            with patch.object(signing.subprocess, "run") as run:
                with self.assertRaises(RuntimeError):
                    signing.verify_app(app)
                run.assert_not_called()
            seal = app / "Contents/_CodeSignature/CodeResources"
            seal.parent.mkdir()
            seal.touch()
            with patch.object(signing.subprocess, "check_output", side_effect=self.file_type), \
                 patch.object(signing.subprocess, "run") as run:
                signing.verify_app(app)
            self.assertIn("--deep", run.call_args_list[0].args[0])
            self.assertEqual({c.args[0][-1] for c in run.call_args_list[1:]},
                             {str(interpreter), str(library)})
            with patch.object(signing.subprocess, "run",
                              side_effect=subprocess.CalledProcessError(1, "codesign")):
                with self.assertRaises(subprocess.CalledProcessError):
                    signing.verify_app(app)


if __name__ == "__main__":
    unittest.main()
