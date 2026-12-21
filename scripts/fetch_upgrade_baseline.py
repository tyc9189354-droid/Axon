"""Fetch a trusted earlier signed stage for the protected native QA workflow."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPO = "tyc9189354-droid/Axon"
FIRST_RUN = "50767516988"
FIRST_SHA = "21b6889192432d52b0ecfb1f12a80cf55b32fc66"
VERSION = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
ASSETS = (
    "Axon-windows-x64.exe", "Axon-windows-x64.exe.sig",
    "Axon-macos-arm64.app.tar.gz", "Axon-macos-arm64.app.tar.gz.sig",
    "Axon-macos-arm64.dmg", "latest.json", "SHA256SUMS.txt",
)


def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=600)


def checked(*args):
    result = gh(*args)
    if result.returncode:
        raise RuntimeError("GitHub baseline retrieval failed.")
    return result.stdout


def fetch(destination: Path):
    if os.environ.get("GITHUB_REPOSITORY") != REPO or os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise RuntimeError("Production baseline retrieval is main-only.")
    if destination.exists():
        raise FileExistsError("Baseline destination already exists.")
    result = gh("api", f"repos/{REPO}/releases/latest")
    if result.returncode == 0:
        release = json.loads(result.stdout)
        tag = release.get("tag_name", "")
        if not VERSION.fullmatch(tag) or release.get("draft") or release.get("prerelease"):
            raise ValueError("Latest release is not a stable baseline.")
        if {a["name"] for a in release["assets"]} != set(ASSETS):
            raise ValueError("Unexpected stable baseline asset set.")
        ref = json.loads(checked("api", f"repos/{REPO}/git/ref/tags/{tag}"))["object"]
        if ref.get("type") != "commit" or not re.fullmatch(r"[0-9a-f]{40}", ref.get("sha", "")):
            raise ValueError("Stable baseline must have an immutable source tag.")
        destination.mkdir()
        for name in ASSETS:
            checked("release", "download", tag, "--repo", REPO, "--pattern", name, "--dir", str(destination))
        after = json.loads(checked("api", f"repos/{REPO}/git/ref/tags/{tag}"))["object"]
        if ref != after:
            raise RuntimeError("Baseline tag changed during download.")
        print(f"Retrieved stable baseline {tag}; independent verification required.")
        return
    if "HTTP 404" not in result.stderr:
        raise RuntimeError("Unable to determine latest stable release.")
    # Bootstrap only from the known protected signing run, never an arbitrary
    # unsigned preview or an owner-provided URL.
    run = json.loads(checked("api", f"repos/{REPO}/actions/runs/{FIRST_RUN}"))
    if (run.get("head_sha") != FIRST_SHA or run.get("head_branch") != "main"
            or run.get("status") != "completed" or run.get("conclusion") != "success"):
        raise RuntimeError("First signed baseline run is not verified.")
    checked("run", "download", FIRST_RUN, "--repo", REPO,
            "--name", "verified-signed-release-candidate", "--dir", str(destination))
    print("Retrieved protected first signed baseline; independent verification required.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: fetch_upgrade_baseline.py DESTINATION")
    fetch(Path(sys.argv[1]))
