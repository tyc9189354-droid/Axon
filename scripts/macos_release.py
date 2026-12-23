"""Protected independent macOS arm64 stable publication; no Windows artifacts."""
from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import fetch_upgrade_baseline as baseline
import stable_release as stable
import verify_native_upgrade as native
from desktop_release import checked_api, gh, digest, validate_binary
from prepare_signed_updater import release_version
from signed_release import RELEASE

ARCH = "macos-arm64"
NAME = "Axon-macos-arm64.app.tar.gz"
DMG = "Axon-macos-arm64.dmg"
PLATFORM = "darwin-aarch64"
FEED = "macos-stable-feed"
MANIFEST = "macos-latest.json"
WORKFLOW = ".github/workflows/signed-macos.yml"
JOBS = {"Signed macOS candidate", "Independently verify macOS signatures",
        "Native signed macOS upgrade"}


def write_stage(source, destination, version, *, macos_channel):
    """Copy authenticated-source files into the exact platform stage layout."""
    destination.mkdir()
    for name in (NAME, NAME + ".sig", DMG):
        shutil.copyfile(source / name, destination / name)
    validate_binary(destination / DMG, DMG)
    signature = (destination / (NAME + ".sig")).read_text(encoding="ascii").strip()
    prefix = "macos-v" if macos_channel else "v"
    native.write_json(destination / "latest.json", {"version": version, "platforms": {
        PLATFORM: {"url": RELEASE + prefix + version + "/" + NAME, "signature": signature}}})
    (destination / "SHA256SUMS.txt").write_text("".join(
        f"{digest(p)}  {p.name}\n" for p in sorted(destination.iterdir())), encoding="ascii")
    return native.inventory(destination, ARCH)


def stage(bundle, destination, key):
    version = release_version()
    with tempfile.TemporaryDirectory() as td:
        temporary = Path(td) / "stage"
        native.stage_platform(bundle, version, temporary, ARCH)
        native.authenticate(temporary, native.inventory(temporary, ARCH), key, ARCH)
        write_stage(temporary, destination, version, macos_channel=True)


def history(repo):
    result = {}
    for release in stable.all_releases(repo):
        if release.get("prerelease") is True:
            continue
        tag = release.get("tag_name", "")
        if not tag.startswith("macos-v"):
            continue
        version = tag[7:]
        stable.version_tuple(version)
        if release.get("draft") is not False or version in result:
            raise RuntimeError("Existing macOS release draft/conflict requires review")
        result[version] = release
    return result


def newest(history):
    return max(history, key=stable.version_tuple, default=None)


def macos_check(directory, key, version):
    meta = native.inventory(directory, ARCH)
    if meta["version"] != version:
        raise ValueError("macOS release version mismatch")
    native.authenticate(directory, meta, key, ARCH)
    validate_binary(directory / DMG, DMG)
    manifest = native.read_json(directory / "latest.json")
    if manifest["platforms"][PLATFORM]["url"] != RELEASE + "macos-v" + version + "/" + NAME:
        raise ValueError("Unexpected macOS release namespace")
    return meta


def remote_layout(directory, output):
    """Never expose macOS-only metadata at global latest.json."""
    output.mkdir()
    for name in (NAME, NAME + ".sig", DMG):
        shutil.copyfile(directory / name, output / name)
    shutil.copyfile(directory / "latest.json", output / MANIFEST)
    (output / "SHA256SUMS.txt").write_text("".join(
        f"{digest(p)}  {p.name}\n" for p in sorted(output.iterdir())), encoding="ascii")
    return {p.name: (p.stat().st_size, digest(p)) for p in output.iterdir()}


def fetch(destination, key):
    if (os.environ.get("GITHUB_REPOSITORY") != stable.REPOSITORY
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        raise RuntimeError("macOS baseline retrieval requires hosted main")
    repo = stable.REPOSITORY
    existing = history(repo)
    version = newest(existing)
    with tempfile.TemporaryDirectory() as td:
        source = Path(td) / "source"
        if version is None:
            baseline.fetch(source)
            meta = native.inventory(source)
            native.authenticate(source, meta, key)
            write_stage(source, destination, meta["version"], macos_channel=False)
        else:
            tag = "macos-v" + version
            ref = checked_api(f"repos/{repo}/git/ref/tags/{tag}")["object"]
            if ref.get("type") != "commit" or not stable.SHA.fullmatch(ref.get("sha", "")):
                raise RuntimeError("Invalid macOS baseline tag")
            source.mkdir()
            for name in (NAME, NAME + ".sig", DMG, MANIFEST, "SHA256SUMS.txt"):
                baseline.checked("release", "download", tag, "--repo", repo, "--pattern", name, "--dir", str(source))
            expected = {p.name: (p.stat().st_size, digest(p)) for p in source.iterdir()}
            stable.verify_remote_assets(repo, existing[version], expected, draft=False)
            if checked_api(f"repos/{repo}/git/ref/tags/{tag}")["object"] != ref:
                raise RuntimeError("macOS baseline tag changed")
            write_stage(source, destination, version, macos_channel=True)
            macos_check(destination, key, version)
            if (source / MANIFEST).read_bytes() != (destination / "latest.json").read_bytes():
                raise RuntimeError("macOS baseline manifest mismatch")


def require_jobs(repo, sha, run_id, attempt):
    run = checked_api(f"repos/{repo}/actions/runs/{run_id}")
    if (run.get("head_sha"), run.get("head_branch"), run.get("run_attempt"), run.get("status")) != (sha, "main", attempt, "in_progress") or run.get("path", "").split("@")[0] != WORKFLOW:
        raise RuntimeError("Unexpected macOS signing workflow identity")
    page = checked_api(f"repos/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    jobs = page["jobs"]
    if page["total_count"] != len(jobs):
        raise RuntimeError("Incomplete job evidence")
    for name in JOBS:
        matches = [j for j in jobs if j.get("name") == name]
        if len(matches) != 1 or (matches[0].get("status"), matches[0].get("conclusion")) != ("completed", "success"):
            raise RuntimeError(f"Required macOS check did not pass: {name}")


def wait_macos_checks(repo, sha):
    required = {"phase1.yml": {"Backend and security (ubuntu-latest)", "Backend and security (macos)",
                              "Frontend", "Tauri shell (macos)", "Offline browser end-to-end",
                              "Optional media (offline generation and browser)"},
                "governance.yml": None, "updater-signature-check.yml": None}
    deadline = time.monotonic() + 25 * 60
    while True:
        ready = True
        for workflow, names in required.items():
            runs = checked_api(f"repos/{repo}/actions/workflows/{workflow}/runs?head_sha={sha}&branch=main&event=push&per_page=20")["workflow_runs"]
            run = max((r for r in runs if r.get("head_sha") == sha and r.get("head_branch") == "main" and r.get("event") == "push"), key=lambda r: r["id"], default=None)
            if run is None:
                ready = False
                continue
            if names is None:
                if run["status"] == "completed" and run["conclusion"] != "success":
                    raise RuntimeError(f"Required check failed: {workflow}")
                ready &= run["status"] == "completed" and run["conclusion"] == "success"
            else:
                page = checked_api(f"repos/{repo}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100")
                if page["total_count"] != len(page["jobs"]):
                    raise RuntimeError("Incomplete regression evidence")
                for name in names:
                    matches = [j for j in page["jobs"] if j.get("name") == name]
                    if len(matches) != 1 or matches[0]["status"] != "completed":
                        ready = False
                    elif matches[0]["conclusion"] != "success":
                        raise RuntimeError(f"Required macOS regression failed: {name}")
        if ready:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("Required macOS checks incomplete")
        time.sleep(15)


def update_feed(repo, sha, manifest, previous_manifest):
    """Atomic GitHub contents update with the existing blob SHA; no force."""
    path = f"repos/{repo}/contents/latest.json"
    ref_path = f"repos/{repo}/git/ref/heads/{FEED}"
    ref = stable.optional_api(ref_path)
    if ref is None:
        if previous_manifest is not None:
            raise RuntimeError("Existing macOS release has no feed branch")
        gh("api", "--method", "POST", f"repos/{repo}/git/refs", "-f", f"ref=refs/heads/{FEED}", "-f", f"sha={sha}")
    old = stable.optional_api(path + f"?ref={FEED}")
    if previous_manifest is not None:
        if old is None or base64.b64decode(old["content"]) != previous_manifest:
            raise RuntimeError("macOS feed does not match previous release")
    elif old is not None:
        raise RuntimeError("Unexpected existing macOS feed")
    args = ["api", "--method", "PUT", path, "-f", f"branch={FEED}", "-f", "message=Advance verified macOS stable feed",
            "-f", "content=" + base64.b64encode(manifest.read_bytes()).decode("ascii")]
    if old:
        args += ["-f", "sha=" + old["sha"]]
    gh(*args)
    current = checked_api(path + f"?ref={FEED}")
    if base64.b64decode(current["content"]) != manifest.read_bytes():
        raise RuntimeError("Published macOS feed differs from verified manifest")


def publish(directory, previous, plan, report, env=os.environ):
    repo, sha = env.get("GITHUB_REPOSITORY"), env.get("GITHUB_SHA", "")
    if (repo != stable.REPOSITORY or env.get("GITHUB_REF") != "refs/heads/main"
            or not stable.SHA.fullmatch(sha) or env.get("GITHUB_EVENT_NAME") not in {"push", "workflow_dispatch"}
            or env.get("AXON_MACOS_STABLE_RELEASE_ENABLED") != "1"
            or env.get("AXON_MACOS_UPDATER_ACCEPTED_SHA") != sha):
        raise RuntimeError("macOS publication requires protected main and exact-SHA real GUI acceptance")
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != sha:
        raise RuntimeError("Checkout SHA mismatch")
    run_id, attempt = int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_ATTEMPT"])
    key, version = env["AXON_UPDATER_PUBLIC_KEY"], release_version()
    macos_check(directory, key, version)
    old_version, new_version = native.check_plan(native.read_json(plan), previous, directory, key, ARCH)
    native.authenticate(previous, native.inventory(previous, ARCH), key, ARCH)
    if native.read_json(report) != {"schema": 1, "kind": "ephemeral-platform-upgrade-v1", "platform": ARCH,
            "previous_version": old_version, "candidate_version": new_version,
            "plan_sha256": digest(plan), "passed": True} or new_version != version:
        raise RuntimeError("Native upgrade report does not match verified plan")
    wait_macos_checks(repo, sha)
    stable.require_main(repo, sha)
    require_jobs(repo, sha, run_id, attempt)
    previous_version = newest(history(repo))
    stable.next_version(previous_version, version)
    if previous_version is not None and old_version != previous_version:
        raise RuntimeError("Upgrade baseline is not the current macOS release")
    tag = "macos-v" + version
    if stable.get_tag(repo, tag, sha, must_exist=False) is not None:
        raise RuntimeError("Existing macOS tag requires review")
    previous_manifest = (previous / "latest.json").read_bytes() if previous_version is not None else None
    feed = stable.optional_api(f"repos/{repo}/contents/latest.json?ref={FEED}")
    if (previous_version is None and feed is not None) or (previous_version is not None and
            (feed is None or base64.b64decode(feed["content"]) != previous_manifest)):
        raise RuntimeError("macOS feed state requires review")
    latest_before = stable.optional_api(f"repos/{repo}/releases/latest")
    with tempfile.TemporaryDirectory() as td:
        output = Path(td) / "release"
        expected = remote_layout(directory, output)
        gh("api", "--method", "POST", f"repos/{repo}/git/refs", "-f", f"ref=refs/tags/{tag}", "-f", f"sha={sha}")
        gh("release", "create", tag, "--repo", repo, "--verify-tag", "--draft", "--latest=false",
           "--title", f"Axon {version} — macOS arm64",
           "--notes", f"macOS-only stable channel. Tested source: {sha}. Tauri updater signatures are not Apple Developer ID/notarization. Existing unsigned preview users must install the signed version once.")
        draft = stable.find_release(repo, tag)
        if draft is None or draft.get("draft") is not True or draft.get("prerelease") is not False:
            raise RuntimeError("macOS draft not created")
        gh("release", "upload", tag, *[str(output / n) for n in sorted(expected)], "--repo", repo)
        uploaded = stable.find_release(repo, tag)
        if uploaded is None or uploaded.get("id") != draft["id"]:
            raise RuntimeError("macOS draft identity changed")
        stable.verify_remote_assets(repo, uploaded, expected, draft=True)
        stable.get_tag(repo, tag, sha)
        stable.require_main(repo, sha)
        require_jobs(repo, sha, run_id, attempt)
        gh("release", "edit", tag, "--repo", repo, "--draft=false", "--latest=false")
        published = stable.find_release(repo, tag)
        if published["id"] != draft["id"]:
            raise RuntimeError("macOS release identity changed")
        stable.verify_remote_assets(repo, published, expected, draft=False)
        stable.get_tag(repo, tag, sha)
        latest_after = stable.optional_api(f"repos/{repo}/releases/latest")
        if latest_before and (not latest_after or latest_before["id"] != latest_after["id"]):
            raise RuntimeError("Global Latest changed unexpectedly; macOS feed not advanced")
        stable.require_main(repo, sha)
        update_feed(repo, sha, directory / "latest.json", previous_manifest)
    print(f"Published signed macOS stable {tag} and verified channel feed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    stage_parser = sub.add_parser("stage")
    stage_parser.add_argument("bundle", type=Path)
    stage_parser.add_argument("directory", type=Path)
    sub.add_parser("fetch").add_argument("directory", type=Path)
    publisher = sub.add_parser("publish")
    for name in ("directory", "previous", "plan", "report"):
        publisher.add_argument(name, type=Path)
    args = parser.parse_args()
    key = os.environ["AXON_UPDATER_PUBLIC_KEY"]
    if args.action == "stage":
        stage(args.bundle, args.directory, key)
    elif args.action == "fetch":
        fetch(args.directory, key)
    else:
        publish(args.directory, args.previous, args.plan, args.report)
