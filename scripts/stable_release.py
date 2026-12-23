"""Fail-closed stable desktop publication after exact-source native upgrade tests.

Only the protected signed-desktop workflow may invoke publish. The source
SemVer is explicit, immutable and shared by all application manifests. The
lightweight tag is reserved atomically; a partial draft is never overwritten.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess

from desktop_release import checked_api, digest, gh, validate_binary, wait_for_checks
from prepare_signed_updater import release_version
from signed_release import RELEASE, verify_signature

REPOSITORY = "tyc9189354-droid/Axon"
BASELINE = "0.2.0"
PLATFORMS = {
    "windows-x86_64": "Axon-windows-x64.exe",
    "darwin-aarch64": "Axon-macos-arm64.app.tar.gz",
}
DMG = "Axon-macos-arm64.dmg"
FILES = frozenset((*PLATFORMS.values(), *(name + ".sig" for name in PLATFORMS.values()), DMG, "latest.json", "SHA256SUMS.txt"))
REQUIRED_JOBS = frozenset((
    "Signed candidate (windows-x64)",
    "Signed candidate (macos-arm64)",
    "Independently verify signed update artifacts",
    "Native signed upgrade (windows-x64)",
    "Native signed upgrade (macos-arm64)",
))
SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
SHA = re.compile(r"[0-9a-f]{40}")


def version_tuple(version):
    if not isinstance(version, str) or not SEMVER.fullmatch(version):
        raise ValueError("Expected plain stable SemVer")
    # NSIS and macOS metadata must be representable on both platforms.
    parts = tuple(int(part) for part in version.split("."))
    if max(parts) > 65535:
        raise ValueError("Stable version exceeds native installer range")
    return parts


def next_version(previous, candidate):
    """First stable baseline or exactly one legitimate SemVer increment."""
    current = version_tuple(candidate)
    if previous is None:
        allowed = {version_tuple(BASELINE)}
    else:
        major, minor, patch = version_tuple(previous)
        allowed = {(major + 1, 0, 0), (major, minor + 1, 0), (major, minor, patch + 1)}
    if current not in allowed:
        raise RuntimeError("Stable release must be the initial baseline or the next SemVer increment")


def json_no_duplicates(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON manifest field")
            result[key] = value
        return result
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs)


def check(directory, key, version):
    """Reverify the exact final release bytes, not just the downloaded CI ZIP."""
    version_tuple(version)
    if not directory.is_dir() or directory.is_symlink() or {p.name for p in directory.iterdir()} != FILES:
        raise ValueError("Stable artifact set must be exact")
    for name in FILES:
        file = directory / name
        if not file.is_file() or file.is_symlink() or file.stat().st_size <= 0:
            raise ValueError("Missing, empty or linked stable asset")
    validate_binary(directory / PLATFORMS["windows-x86_64"], PLATFORMS["windows-x86_64"])
    validate_binary(directory / DMG, DMG)
    with (directory / PLATFORMS["darwin-aarch64"]).open("rb") as source:
        if source.read(2) != b"\x1f\x8b":
            raise ValueError("Invalid macOS updater archive")
    hashes = {name: digest(directory / name) for name in sorted(FILES)}
    expected = "".join(f"{hashes[name]}  {name}\n" for name in sorted(FILES - {"SHA256SUMS.txt"}))
    if (directory / "SHA256SUMS.txt").read_text(encoding="ascii") != expected:
        raise ValueError("Stable release checksum mismatch")
    if (directory / "latest.json").stat().st_size > 65536:
        raise ValueError("Stable update manifest is too large")
    manifest = json_no_duplicates(directory / "latest.json")
    if not isinstance(manifest, dict) or set(manifest) not in ({"version", "platforms"}, {"version", "platforms", "pub_date"}):
        raise ValueError("Unexpected update manifest fields")
    if manifest["version"] != version or not isinstance(manifest["platforms"], dict) or set(manifest["platforms"]) != set(PLATFORMS):
        raise ValueError("Stable update manifest version/platform mismatch")
    if "pub_date" in manifest:
        date = manifest["pub_date"]
        if not isinstance(date, str) or not date.endswith("Z"):
            raise ValueError("Invalid manifest publication date")
        dt.datetime.fromisoformat(date)
    for platform, name in PLATFORMS.items():
        signature = verify_signature(directory / name, directory / (name + ".sig"), key, version)
        expected_item = {"url": f"{RELEASE}v{version}/{name}", "signature": signature}
        if manifest["platforms"][platform] != expected_item:
            raise ValueError("Stable update manifest URL/signature mismatch")
    return {name: (directory.joinpath(name).stat().st_size, sha256) for name, sha256 in hashes.items()}


def require_context(env):
    repo = env.get("GITHUB_REPOSITORY")
    sha = env.get("GITHUB_SHA", "")
    if (repo != REPOSITORY or not SHA.fullmatch(sha) or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_EVENT_NAME") not in {"push", "workflow_dispatch"}):
        raise RuntimeError("Stable releases require the exact protected main workflow")
    if env.get("AXON_STABLE_RELEASE_ENABLED") != "1" or env.get("AXON_NATIVE_UPDATER_ACCEPTED") != "1":
        raise RuntimeError("Stable publication and native updater acceptance must be explicitly enabled")
    run_id = env.get("GITHUB_RUN_ID", "")
    attempt = env.get("GITHUB_RUN_ATTEMPT", "")
    if not run_id.isascii() or not run_id.isdecimal() or not attempt.isascii() or not attempt.isdecimal():
        raise RuntimeError("Missing or invalid signed workflow run identity")
    actual = subprocess.run(["git", "rev-parse", "HEAD"], check=True, text=True, capture_output=True).stdout.strip()
    if actual != sha:
        raise RuntimeError("Checkout does not match the signed workflow SHA")
    return repo, sha, int(run_id), int(attempt)


def require_main(repo, sha):
    ref = checked_api(f"repos/{repo}/git/ref/heads/main")["object"]
    if ref.get("type") != "commit" or ref.get("sha") != sha:
        raise RuntimeError("Main changed during stable publication")


def require_native_checks(repo, sha, run_id, attempt, event):
    run = checked_api(f"repos/{repo}/actions/runs/{run_id}")
    if (run.get("head_sha") != sha or run.get("head_branch") != "main" or run.get("event") != event
            or run.get("path") not in {".github/workflows/signed-desktop.yml", ".github/workflows/signed-desktop.yml@refs/heads/main"}
            or run.get("run_attempt") != attempt
            or run.get("status") != "in_progress"):
        raise RuntimeError("Signed workflow metadata does not match current main")
    page = checked_api(f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    jobs = page["jobs"]
    if page["total_count"] != len(jobs) or len(jobs) > 100:
        raise RuntimeError("Incomplete signed workflow job evidence")
    for name in REQUIRED_JOBS:
        matches = [job for job in jobs if job.get("name") == name]
        if len(matches) != 1 or matches[0].get("status") != "completed" or matches[0].get("conclusion") != "success":
            raise RuntimeError(f"Required signed workflow job did not pass: {name}")


def optional_api(path):
    response = gh("api", path, check=False)
    if response.returncode == 0:
        return json.loads(response.stdout)
    if "HTTP 404" in response.stderr:
        return None
    raise RuntimeError("Could not verify remote release state")


def get_tag(repo, tag, sha, *, must_exist=True):
    ref = optional_api(f"repos/{repo}/git/ref/tags/{tag}")
    if ref is None:
        if must_exist:
            raise RuntimeError("Stable tag is missing")
        return None
    if ref.get("object", {}).get("type") != "commit" or ref["object"].get("sha") != sha:
        raise RuntimeError("Existing release tag does not match the tested commit")
    return ref


def all_releases(repo):
    # Do not mistake only the first page for the version history. Bound the
    # maximum request count and refuse to proceed if the listing is incomplete.
    releases = []
    for page in range(1, 101):
        items = checked_api(f"repos/{repo}/releases?per_page=100&page={page}")
        if not isinstance(items, list):
            raise RuntimeError("Invalid GitHub release listing")
        releases.extend(items)
        if len(items) < 100:
            return releases
    raise RuntimeError("Release history is too large to validate")


def prior_version(repo, own_tag=None):
    stable = {}
    for release in all_releases(repo):
        tag = release.get("tag_name", "")
        # Never publish while another stable draft is pending review.
        if release.get("prerelease") is True:
            continue
        if isinstance(tag, str) and (
                (tag.startswith("windows-v") and SEMVER.fullmatch(tag[9:]))
                or (tag.startswith("macos-v") and SEMVER.fullmatch(tag[7:]))):
            continue
        if not isinstance(tag, str) or not tag.startswith("v") or not SEMVER.fullmatch(tag[1:]):
            raise RuntimeError("Unexpected stable release version in history")
        if tag == own_tag and release.get("draft") is True:
            continue
        if release.get("draft") is not False:
            raise RuntimeError("Existing stable draft requires review")
        if tag in stable:
            raise RuntimeError("Duplicate stable release tag")
        stable[tag] = release
    latest = optional_api(f"repos/{repo}/releases/latest")
    if not stable:
        if latest is not None and not (
                isinstance(latest.get("tag_name"), str)
                and ((latest["tag_name"].startswith("windows-v") and SEMVER.fullmatch(latest["tag_name"][9:]))
                     or (latest["tag_name"].startswith("macos-v") and SEMVER.fullmatch(latest["tag_name"][7:])))
                and latest.get("draft") is False and latest.get("prerelease") is False):
            raise RuntimeError("Latest release conflicts with stable version history")
        return None
    newest = max(stable, key=lambda item: version_tuple(item[1:]))
    if latest is None or latest.get("tag_name") != newest or latest.get("id") != stable[newest].get("id"):
        raise RuntimeError("Latest stable release conflicts with monotonic version history")
    return newest[1:]


def verify_remote_assets(repo, release, expected, *, draft):
    if (release.get("draft") is not draft or release.get("prerelease") is not False
            or type(release.get("id")) is not int):
        raise RuntimeError("Remote stable release state mismatch")
    assets = checked_api(f"repos/{repo}/releases/{release['id']}/assets?per_page=100")
    names = [asset.get("name") for asset in assets]
    if len(names) != len(expected) or set(names) != set(expected):
        raise RuntimeError("Remote release assets differ from the verified set")
    for asset in assets:
        size, sha256 = expected[asset["name"]]
        if (asset.get("state") != "uploaded" or asset.get("size") != size
                or asset.get("digest") != f"sha256:{sha256}"):
            raise RuntimeError("Remote release asset is not byte-identical")


def find_release(repo, tag):
    # The release-by-tag endpoint can omit drafts. The authenticated release
    # listing includes drafts, so never infer absence from that endpoint alone.
    matches = [item for item in all_releases(repo) if item.get("tag_name") == tag]
    if len(matches) > 1:
        raise RuntimeError("Duplicate releases for stable tag")
    return matches[0] if matches else None


def publish(directory, env=os.environ):
    repo, sha, run_id, attempt = require_context(env)
    version = release_version()
    expected = check(directory, env["AXON_UPDATER_PUBLIC_KEY"], version)
    tag = f"v{version}"
    # The workflow's own native candidates, independent signature verification
    # and both real upgrade jobs must all succeed before any network writes.
    wait_for_checks(repo, sha)
    require_main(repo, sha)
    require_native_checks(repo, sha, run_id, attempt, env["GITHUB_EVENT_NAME"])
    existing = find_release(repo, tag)
    if existing is not None:
        if existing.get("draft") is True:
            raise RuntimeError("Existing stable draft requires review; never overwrite")
        get_tag(repo, tag, sha)
        verify_remote_assets(repo, existing, expected, draft=False)
        if prior_version(repo) != version:
            raise RuntimeError("Cannot change latest or re-publish older stable release")
        print(f"Stable release {tag} already verified; preserving its assets.")
        return
    next_version(prior_version(repo), version)
    if get_tag(repo, tag, sha, must_exist=False) is not None:
        raise RuntimeError("Existing stable tag requires review; never attach or overwrite")
    require_main(repo, sha)
    # Atomically reserve an immutable lightweight tag. GH release creation may
    # defer tag creation for drafts; explicitly create it first to avoid a
    # branch/tag race. A failed run leaves only a tag/draft for human review.
    gh("api", "--method", "POST", f"repos/{repo}/git/refs", "-f", f"ref=refs/tags/{tag}", "-f", f"sha={sha}")
    get_tag(repo, tag, sha)
    notes = (
        f"Axon stable Tauri-signed update channel. Tested source commit: {sha}.\n\n"
        "Windows x64 and Apple Silicon macOS graphical installation. "
        "Updates are cryptographically verified by the embedded Tauri public key. "
        "Existing unsigned previews require one manual installation. "
        "Tauri signatures do not establish Windows Authenticode or Apple Developer ID/notarization trust. "
        "Follow your operating system's security policy. Existing user data remains outside the install directory."
    )
    gh("release", "create", tag, "--repo", repo, "--verify-tag", "--title", f"Axon {tag}", "--notes", notes, "--draft", "--latest=false")
    draft = find_release(repo, tag)
    if draft is None or draft.get("draft") is not True or draft.get("prerelease") is not False:
        raise RuntimeError("Stable draft was not created")
    gh("release", "upload", tag, *[str(directory / name) for name in sorted(FILES)], "--repo", repo)
    uploaded = find_release(repo, tag)
    if uploaded is None or uploaded["id"] != draft["id"]:
        raise RuntimeError("Stable draft identity changed during upload")
    verify_remote_assets(repo, uploaded, expected, draft=True)
    get_tag(repo, tag, sha)
    # Check latest again after potentially lengthy uploads. A concurrent stable
    # publication or a changed main must leave this draft unpublished.
    next_version(prior_version(repo, own_tag=tag), version)
    require_main(repo, sha)
    require_native_checks(repo, sha, run_id, attempt, env["GITHUB_EVENT_NAME"])
    gh("release", "edit", tag, "--repo", repo, "--draft=false", "--latest=true")
    published = find_release(repo, tag)
    if published is None or published["id"] != draft["id"]:
        raise RuntimeError("Published stable release identity mismatch")
    verify_remote_assets(repo, published, expected, draft=False)
    if prior_version(repo) != version:
        raise RuntimeError("Stable release was not promoted to Latest")
    get_tag(repo, tag, sha)
    print(f"Published immutable stable release {tag} from verified commit {sha}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "publish"):
        sub.add_parser(name).add_argument("directory", type=Path)
    sub.add_parser("version")
    args = parser.parse_args()
    if args.command == "version":
        print(release_version())
    elif args.command == "check":
        check(args.directory, os.environ["AXON_UPDATER_PUBLIC_KEY"], release_version())
        print("Stable artifacts and exact manifest reverified.")
    else:
        publish(args.directory)
