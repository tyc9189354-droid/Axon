"""Build two real, disposable-key native installers on isolated validation CI.

The fixture key never leaves this runner. Only public key and signed packages
are uploaded. Neither package is a production candidate.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PRIOR = "7f5043a4bf4d2b15b3e906b1791d5c35f1ce0c77"
CLI = ROOT / "node_modules/@tauri-apps/cli/tauri.js"
BUNDLE = ROOT / "src-tauri/target/release/bundle"


def run(*args, env=None, quiet=False):
    return subprocess.run([str(a) for a in args], check=True, cwd=ROOT,
                          env=env, capture_output=quiet, text=True)


def main():
    allowed_envs = {"github-hosted", "self-hosted"} if sys.platform == "darwin" else {"github-hosted"}
    if (os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") not in allowed_envs
            or os.environ.get("GITHUB_REF") != "refs/heads/phase14-validation"):
        raise RuntimeError("Disposable upgrade builds are restricted to the validation runner.")
    platform = sys.argv[1]
    expected = "windows-x64" if sys.platform == "win32" else "macos-arm64" if sys.platform == "darwin" else None
    if platform != expected:
        raise RuntimeError("Unexpected native fixture platform.")
    candidate = run("git", "rev-parse", "HEAD", quiet=True).stdout.strip()
    if candidate != os.environ.get("GITHUB_SHA"):
        raise RuntimeError("Validation checkout is not the expected candidate.")
    output = ROOT / "ci-upgrade"
    output.mkdir()
    candidate_version = run(sys.executable, "scripts/release_version.py", "check", quiet=True).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="axon-disposable-signing-") as tmp:
        key = Path(tmp) / "test-only.key"
        # Capture CLI output; no private key leaves this disposable runner.
        run("node", CLI, "signer", "generate", "--ci", "-p", "", "-w", key, quiet=True)
        public = Path(str(key) + ".pub").read_text(encoding="ascii")
        (output / "test-only.pub").write_text(public, encoding="ascii")
        env = {**os.environ, "AXON_UPDATER_PUBLIC_KEY": public,
               "AXON_SIGNED_UPDATER": "1", "TAURI_SIGNING_PRIVATE_KEY": key.read_text(encoding="ascii"),
               "TAURI_SIGNING_PRIVATE_KEY_PASSWORD": ""}
        # Do not let the fixture inherit a production GitHub OAuth client ID.
        env.pop("VITE_AXON_GITHUB_CLIENT_ID", None)

        def build():
            for path in (ROOT / "src-tauri/installer-runtime", BUNDLE):
                if path.exists():
                    shutil.rmtree(path)
            run(sys.executable, "scripts/prepare_desktop_runtime.py")
            run(sys.executable, "scripts/prepare_signed_updater.py", env={**os.environ, "AXON_UPDATER_PUBLIC_KEY": public})
            if sys.platform == "darwin":
                run(sys.executable, "scripts/macos_signing.py", "sign-runtime", "src-tauri/installer-runtime")
            run("node", CLI, "icon", "src-tauri/icons/icon.png", "--output", "src-tauri/icons")
            run("node", CLI, "build", "--config", "src-tauri/tauri.signed.generated.json",
                "--bundles", "nsis" if platform == "windows-x64" else "app,dmg", env=env)

        build()
        run(sys.executable, "scripts/verify_native_upgrade.py", "stage-platform", "--platform", platform,
            "--bundle", BUNDLE, "--version", candidate_version, "--output", output / "candidate")
        # Reset tracked generated icon files before checking out the exact prior
        # commit. This is a fresh CI checkout; never used on a development host.
        run("git", "restore", "--", "src-tauri/icons")
        run("git", "checkout", "--detach", PRIOR)
        try:
            build()
        finally:
            run("git", "restore", "--", "src-tauri/icons")
            run("git", "checkout", "--detach", candidate)
        run(sys.executable, "scripts/verify_native_upgrade.py", "stage-platform", "--platform", platform,
            "--bundle", BUNDLE, "--version", "0.1.0", "--output", output / "previous")
    print("Two native fixture versions built; private test key discarded.")


if __name__ == "__main__":
    main()
