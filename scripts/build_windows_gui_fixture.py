"""Build two real GUI-only signed NSIS packages in detached worktrees.

Never use production signing credentials or change the production endpoint.
The disposable key, loopback-only transport and fixture identifier cannot
authenticate to a production Axon install. No private material is uploaded.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from bootstrap_signed_baseline import PRIOR_SOURCE
from release_version import bump, checked_version
from verify_native_upgrade import stage_platform

ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = "http://127.0.0.1:18765/"
DEBUG_PORT = 18766
DEBUG_ARGS = f"--remote-debugging-port={DEBUG_PORT} --remote-debugging-address=127.0.0.1"
IDENTIFIER = "com.axon.studio.guiqa"
OLD, NEW = "0.1.1", "0.2.0"
GITHUB_ENDPOINT = "https://github.com/tyc9189354-droid/Axon/releases/latest/download/latest.json"
WINDOWS_ENDPOINT = "https://raw.githubusercontent.com/tyc9189354-droid/Axon/windows-stable-feed/latest.json"
ASSET_PREFIX = "https://github.com/tyc9189354-droid/Axon/releases/download/"


def run(root, *args, env=None, capture=False):
    # Windows npm is a .cmd file. Invoke the JS CLI through node once installed.
    return subprocess.run([str(a) for a in args], cwd=root, env=env, check=True,
                          capture_output=capture, text=True)


def git(root, *args):
    return run(root, "git", *args, capture=True).stdout.strip()


def replace_once(source, before, after):
    if source.count(before) != 1:
        raise ValueError("Fixture endpoint patch is no longer exact")
    return source.replace(before, after, 1)


def patch_fixture(root, *, candidate):
    config_path = root / "src-tauri/tauri.conf.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config["identifier"] != "com.axon.studio":
        raise ValueError("Unexpected production application identifier")
    windows = config["app"]["windows"]
    if (len(windows) != 1 or windows[0].get("label") != "main"
            or "additionalBrowserArgs" in windows[0]):
        raise ValueError("Unexpected production WebView configuration")
    # WebView2 can ignore environment overrides on elevated hosted runners.
    # Use its environment-options API via Tauri, only in detached fixtures.
    windows[0]["additionalBrowserArgs"] = DEBUG_ARGS
    config["identifier"] = IDENTIFIER
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    path = root / "src-tauri/src/updater.rs"
    source = path.read_text(encoding="utf-8")
    source = replace_once(source, GITHUB_ENDPOINT, LOOPBACK + "latest.json")
    source = replace_once(source, ASSET_PREFIX, LOOPBACK + "download/")
    # Candidate uses its real Windows channel allowlist; historical source
    # keeps its original v-tag allowlist. Only the fixed origin changes.
    if candidate:
        source = replace_once(source, WINDOWS_ENDPOINT, LOOPBACK + "latest.json")
    path.write_text(source, encoding="utf-8")


def fixture_config(root, public):
    path = root / "src-tauri/tauri.installer.conf.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["bundle"]["createUpdaterArtifacts"] = True
    config["plugins"] = {"updater": {"pubkey": public,
        "endpoints": [LOOPBACK + "latest.json"], "requireSignedVersion": True,
        "dangerousInsecureTransportProtocol": True, "windows": {"installMode": "passive"}}}
    output = root / "src-tauri/tauri.gui-fixture.generated.json"
    output.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return output


def require_runner():
    if (sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.environ.get("GITHUB_REPOSITORY") != "tyc9189354-droid/Axon"
            or git(ROOT, "rev-parse", "HEAD") != os.environ.get("GITHUB_SHA")):
        raise RuntimeError("GUI fixtures require exact GitHub-hosted Windows checkout")
    if any(os.environ.get(k) for k in ("TAURI_SIGNING_PRIVATE_KEY",
             "TAURI_SIGNING_PRIVATE_KEY_PATH", "TAURI_SIGNING_PRIVATE_KEY_PASSWORD",
             "AXON_UPDATER_PUBLIC_KEY", "VITE_AXON_GITHUB_CLIENT_ID")):
        raise RuntimeError("Production credentials must not be present in GUI fixture job")


def main():
    require_runner()
    sha = git(ROOT, "rev-parse", "HEAD")
    if checked_version(ROOT) != NEW:
        raise ValueError("First Windows GUI acceptance is pinned to 0.2.0; review the next baseline")
    output = ROOT / "ci-windows-gui"
    output.mkdir()
    # Build in isolated worktrees. The checked out candidate is never modified.
    with tempfile.TemporaryDirectory(prefix="axon-gui-", dir=os.environ["RUNNER_TEMP"]) as tmp:
        temp = Path(tmp)
        key = temp / "fixture.key"
        worktrees = []
        try:
            for label, commit in (("candidate", sha), ("previous", PRIOR_SOURCE)):
                root = temp / label
                git(ROOT, "worktree", "add", "--detach", str(root), commit)
                worktrees.append(root)
                if git(root, "rev-parse", "HEAD") != commit or git(root, "status", "--porcelain"):
                    raise RuntimeError("Fixture checkout is not clean and exact")
                if label == "previous":
                    if checked_version(root) != "0.1.0":
                        raise ValueError("Historical baseline changed")
                    bump(root, OLD)
                patch_fixture(root, candidate=label == "candidate")
                version = NEW if label == "candidate" else OLD
                run(root, "cmd.exe", "/d", "/c", "npm ci --no-audit --no-fund")
                run(root, "cmd.exe", "/d", "/c", "npm audit --audit-level=high")
                cli = root / "node_modules/@tauri-apps/cli/tauri.js"
                if not key.exists():
                    run(root, "node", cli, "signer", "generate", "--ci", "-p", "", "-w", key, capture=True)
                public = Path(str(key) + ".pub").read_text(encoding="ascii")
                config = fixture_config(root, public)
                run(root, sys.executable, "scripts/prepare_desktop_runtime.py")
                run(root, "node", cli, "icon", "src-tauri/icons/icon.png", "--output", "src-tauri/icons")
                env = {**os.environ, "AXON_SIGNED_UPDATER": "1",
                       "TAURI_SIGNING_PRIVATE_KEY": key.read_text(encoding="ascii"),
                       "TAURI_SIGNING_PRIVATE_KEY_PASSWORD": ""}
                env.pop("AXON_WINDOWS_RELEASE_CHANNEL", None)
                if label == "candidate":
                    env["AXON_WINDOWS_RELEASE_CHANNEL"] = "1"
                run(root, "node", cli, "build", "--config", config, "--bundles", "nsis", env=env)
                stage_platform(root / "src-tauri/target/release/bundle", version, output / label, "windows-x64")
            (output / "test-only.pub").write_text(public, encoding="ascii")
            (output / "fixture.json").write_text(json.dumps({"source_sha": sha,
                "previous_source": PRIOR_SOURCE, "previous_version": OLD, "candidate_version": NEW,
                "kind": "isolated-gui-fixture-v1"}) + "\n", encoding="utf-8")
        finally:
            # Only remove the private, generated worktrees. The runner is disposable.
            key.unlink(missing_ok=True)
            for root in reversed(worktrees):
                git(ROOT, "worktree", "remove", "--force", str(root))
    print("GUI-only signed fixtures prepared; disposable key destroyed.")


if __name__ == "__main__":
    main()
