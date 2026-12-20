"""Build only: stage a relocatable, lockfile-verified native Python runtime.

Never run this on an end user's machine. No workspace or user configuration is
included. The packaged app uses the bundled interpreter, not PATH or uv.
"""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
STAGE = ROOT / "src-tauri" / "installer-runtime"

def run(args, *, env=None, cwd=BACKEND, capture=False):
    return subprocess.run(args, cwd=cwd, env=env, check=True,
                          text=True, capture_output=capture)

def main():
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("Build host must have uv.")
    if STAGE.exists():
        raise SystemExit("Remove existing installer-runtime build staging before building.")
    if sys.platform not in ("win32", "darwin"):
        raise SystemExit("Installer runtime is built separately on Windows and macOS.")
    with tempfile.TemporaryDirectory(prefix="axon-runtime-") as temp:
        temp = Path(temp).resolve()
        env = os.environ | {"UV_PYTHON_INSTALL_DIR": str(temp / "python")}
        run([uv, "python", "install", "3.12", "--no-bin", "--no-registry"], env=env)
        executable = Path(run([uv, "python", "find", "--managed-python", "--no-project",
                               "3.12"], env=env, capture=True).stdout.strip()).resolve()
        base = Path(run([str(executable), "-I", "-c", "import sys;print(sys.base_prefix)"],
                        capture=True).stdout.strip()).resolve()
        if not base.is_relative_to(temp):
            raise RuntimeError("Expected an isolated uv-managed Python build.")
        relative = executable.relative_to(base)
        STAGE.mkdir()
        shutil.copytree(base, STAGE / "python", symlinks=False)
        packaged_python = STAGE / "python" / relative
        requirements = temp / "requirements.txt"
        run([uv, "export", "--locked", "--no-dev", "--no-emit-project",
             "--output-file", str(requirements)])
        run([uv, "pip", "install", "--python", str(packaged_python), "--target",
             str(STAGE / "packages"), "--require-hashes", "--only-binary", ":all:",
             "-r", str(requirements)])
        shutil.copytree(BACKEND / "app", STAGE / "app",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env*"))
        shutil.copyfile(ROOT / "scripts" / "installer_bootstrap.py", STAGE / "bootstrap.py")
        (STAGE / "manifest.json").write_text(json.dumps({
            "format": 1, "python": (Path("python") / relative).as_posix(),
        }), encoding="utf-8")
        run([str(packaged_python), "-I", "-B", str(STAGE / "bootstrap.py"), "--check"])
        print("Prepared installer runtime.")
if __name__ == "__main__":
    main()
