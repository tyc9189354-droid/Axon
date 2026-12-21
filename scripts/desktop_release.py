"""Release only tested Windows x64 + macOS arm64 preview binaries from main.

Every verified main push has its own immutable SHA-derived preview tag.
Never overwrite a release, publish from a validation branch, or release
before the exact SHA's checks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
ASSETS = {"Axon-windows-x64": ("*.exe", "Axon-windows-x64.exe"),
          "Axon-macos-arm64": ("*.dmg", "Axon-macos-arm64.dmg")}


def release_tag(sha):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Invalid source SHA")
    policy = json.loads((ROOT / "release/preview.json").read_text())
    if policy != {"strategy": "commit-sha"}:
        raise ValueError("Expected automatic commit-SHA preview policy")
    version = json.loads((ROOT / "src-tauri/tauri.conf.json").read_text())["version"]
    if not isinstance(version, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", version):
        raise ValueError("Native app version must be a stable SemVer base")
    # Prefix with g so even an all-numeric SHA is a legal SemVer identifier.
    return f"v{version}-preview.g{sha}"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate_binary(path, name):
    if path.is_symlink() or not path.is_file() or path.stat().st_size < 1024:
        raise ValueError("Invalid installer artifact")
    with path.open("rb") as f:
        if name.endswith(".exe"):
            if f.read(2) != b"MZ":
                raise ValueError("Invalid Windows installer")
        else:
            f.seek(-512, 2)
            if f.read(4) != b"koly":
                raise ValueError("Invalid macOS disk image")


def prepare(source, destination):
    if destination.exists():
        raise FileExistsError("Release staging already exists")
    destination.mkdir()
    for artifact, (pattern, name) in ASSETS.items():
        files = list((source / artifact).rglob(pattern))
        if len(files) != 1:
            raise ValueError(f"Expected exactly one {artifact} installer")
        validate_binary(files[0], name)
        shutil.copyfile(files[0], destination / name)
    hashes = [f"{digest(destination / name)}  {name}" for _, name in ASSETS.values()]
    (destination / "SHA256SUMS.txt").write_text("\n".join(hashes) + "\n", encoding="ascii")
    print("Two installer assets and SHA-256 checksums prepared.")


def gh(*args, check=True):
    return subprocess.run(["gh", *args], check=check, text=True, capture_output=True)


def checked_api(path):
    return json.loads(gh("api", path).stdout)


def wait_for_checks(repo, sha):
    deadline = time.monotonic() + 25 * 60
    required = ("phase1.yml", "governance.yml", "updater-signature-check.yml")
    while True:
        states = []
        for workflow in required:
            data = checked_api(f"repos/{repo}/actions/workflows/{workflow}/runs?head_sha={sha}&branch=main&event=push&per_page=20")
            runs = [r for r in data["workflow_runs"] if r["head_sha"] == sha and r["head_branch"] == "main" and r["event"] == "push"]
            run = max(runs, key=lambda r: r["id"], default=None)
            if run is not None and run["status"] == "completed" and run["conclusion"] != "success":
                raise RuntimeError(f"Required check failed: {workflow}")
            states.append(run is not None and run["status"] == "completed" and run["conclusion"] == "success")
        if all(states):
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("Exact main-commit regression checks not complete")
        time.sleep(15)


def publish(directory):
    repo, sha = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_SHA"]
    if os.environ.get("GITHUB_REF") != "refs/heads/main" or os.environ.get("GITHUB_EVENT_NAME") != "push":
        raise RuntimeError("Releases only from main push")
    tag = release_tag(sha)
    names = [name for _, name in ASSETS.values()]
    for name in names:
        validate_binary(directory / name, name)
    sums = "\n".join(f"{digest(directory / name)}  {name}" for name in names) + "\n"
    if (directory / "SHA256SUMS.txt").read_text(encoding="ascii") != sums:
        raise ValueError("Artifact digest mismatch")
    existing = gh("release", "view", tag, "--repo", repo, "--json", "isDraft,isPrerelease,assets", check=False)
    if existing.returncode == 0:
        info = json.loads(existing.stdout)
        if info["isDraft"]:
            raise RuntimeError("Existing draft requires maintainer review; never overwrite assets")
        ref = checked_api(f"repos/{repo}/git/ref/tags/{tag}")["object"]
        if (ref.get("type") != "commit" or ref.get("sha") != sha
                or not info["isPrerelease"]
                or {asset["name"] for asset in info["assets"]} != set(names + ["SHA256SUMS.txt"])):
            raise RuntimeError("Existing release does not match source commit or expected preview assets")
        print(f"Verified preview {tag} already exists; preserving original assets.")
        return
    # Prevent attachment to an existing unrelated tag. The API error must be
    # an actual not-found result; any other error fails closed.
    ref = gh("api", f"repos/{repo}/git/ref/tags/{tag}", check=False)
    if ref.returncode == 0 or "HTTP 404" not in ref.stderr:
        raise RuntimeError("Preview tag exists or could not be checked")
    wait_for_checks(repo, sha)
    # Main may have advanced while CI ran. Permit exact tested ancestors, but
    # never publish a commit that was removed from main's history.
    comparison = checked_api(f"repos/{repo}/compare/{sha}...main")
    if (comparison.get("status") not in {"identical", "ahead"}
            or comparison.get("merge_base_commit", {}).get("sha") != sha):
        raise RuntimeError("Source commit is no longer in main history")
    notes = f"""Source commit: {sha}. Release identity: {tag}.

Desktop preview for Windows x64 and macOS 14+ Apple Silicon (macOS uses ad-hoc code signing, not Apple Developer ID).

Download the .exe or .dmg below and use the graphical installer. No Python, Node.js, Rust, uv, or terminal commands are needed. On Windows, WebView2 may be installed by the setup program; macOS users drag Axon into Applications. SSH initialization is local, GitHub is optional, and enabling an inbound SSH server remains an OS-authorized action.

Package smoke tests verify installed backend readiness, isolated SSH setup and shutdown; macOS additionally verifies the disk image, app resource seal and native runtime signatures. Full GUI validation, publisher signing and Apple notarization are not certified; this is a pre-release, not a trusted production installer. macOS may still show an unidentified-developer warning; do not bypass OS security policy or open a package reported as damaged. Intel Mac and Windows ARM64 are unsupported. Optional media binaries and model providers are not bundled.

The SHA256SUMS.txt is a corruption/integrity check, not a cryptographic publisher signature. Automatic installation of updates is not enabled.
"""
    assets = [str(directory / name) for name in names + ["SHA256SUMS.txt"]]
    gh("release", "create", tag, *assets, "--repo", repo, "--target", sha,
       "--title", f"Axon {tag} — Desktop preview", "--notes", notes, "--draft", "--prerelease")
    gh("release", "edit", tag, "--repo", repo, "--draft=false", "--prerelease", "--latest=false")
    print(f"Published {tag} from verified commit {sha}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("source", type=Path)
    prep.add_argument("destination", type=Path)
    pub = sub.add_parser("publish")
    pub.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.source, args.destination)
    else:
        publish(args.directory)
