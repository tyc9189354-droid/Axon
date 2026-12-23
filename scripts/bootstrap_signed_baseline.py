"""Prepare the approved, unpublished first-upgrade baseline on protected CI only."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

from release_version import FILES, bump, checked_version
from signed_release import stage

REPO = "tyc9189354-droid/Axon"
ROOT = Path(__file__).resolve().parents[1]
PRIOR_SOURCE = "7f5043a4bf4d2b15b3e906b1791d5c35f1ce0c77"
PRIOR_VERSION = "0.1.0"
BASELINE_VERSION = "0.1.1"
WORKFLOW_PATH = ".github/workflows/signed-bootstrap-baseline.yml"
ARTIFACT = "verified-signed-bootstrap-baseline"


def git(root: Path, *args) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, text=True, timeout=30).stdout.strip()


def require_protected_request():
    sha = os.environ.get("GITHUB_SHA", "")
    allowed_envs = {"github-hosted", "self-hosted"} if sys.platform == "darwin" else {"github-hosted"}
    if (os.environ.get("GITHUB_REPOSITORY") != REPO
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") not in allowed_envs
            or not re.fullmatch(r"[0-9a-f]{40}", sha)
            or git(ROOT, "rev-parse", "HEAD") != sha):
        raise RuntimeError("Bootstrap baseline requires the exact protected main checkout.")


def prepare(root: Path) -> None:
    require_protected_request()
    if (root.is_symlink() or root.resolve(strict=True) != ROOT / "baseline-source"
            or git(root, "rev-parse", "HEAD") != PRIOR_SOURCE
            or git(root, "status", "--porcelain")):
        raise RuntimeError("Expected a clean checkout of the approved Phase 13 source.")
    if checked_version(root) != PRIOR_VERSION:
        raise ValueError("Unexpected historic source version.")
    # Only the synchronized metadata changes. Historical source and tags are
    # untouched; this older, distinct version is a private test candidate.
    bump(root, BASELINE_VERSION)
    changed = set(git(root, "diff", "--name-only").splitlines())
    if changed != set(FILES) or checked_version(root) != BASELINE_VERSION:
        raise RuntimeError("Unexpected baseline source or version changes.")
    print(f"Prepared approved Phase 13 source as unpublished {BASELINE_VERSION}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("prepare")
    staging = sub.add_parser("stage")
    staging.add_argument("source", type=Path)
    staging.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(ROOT / "baseline-source")
    else:
        require_protected_request()
        stage(args.source, args.destination, os.environ["AXON_UPDATER_PUBLIC_KEY"], BASELINE_VERSION)


if __name__ == "__main__":
    main()
