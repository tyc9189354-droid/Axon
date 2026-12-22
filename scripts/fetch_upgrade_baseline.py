"""Fetch a trusted earlier signed stage for the protected native QA workflow."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

from bootstrap_signed_baseline import (ARTIFACT, BASELINE_VERSION, REPO, WORKFLOW_PATH,
                                       require_protected_request)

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


def require_unpublished_bootstrap():
    require_protected_request()
    for endpoint in ("releases/latest", f"git/ref/tags/v{BASELINE_VERSION}",
                     f"releases/tags/v{BASELINE_VERSION}"):
        result = gh("api", f"repos/{REPO}/{endpoint}")
        if result.returncode == 0 or "HTTP 404" not in result.stderr:
            raise RuntimeError("Bootstrap requires no stable release or public baseline version.")
    print("Unpublished first-release bootstrap confirmed.")


def select_bootstrap_run():
    """Select a completed approved baseline run on this source's main ancestry."""
    sha = os.environ.get("GITHUB_SHA", "")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError("Exact candidate source SHA required for bootstrap.")
    workflow = json.loads(checked("api", f"repos/{REPO}/actions/workflows/{Path(WORKFLOW_PATH).name}"))
    workflow_id = workflow.get("id")
    if type(workflow_id) is not int or workflow_id <= 0 or workflow.get("path") != WORKFLOW_PATH:
        raise RuntimeError("Unexpected protected bootstrap workflow.")
    result = json.loads(checked("api", f"repos/{REPO}/actions/workflows/{workflow_id}/runs"
                                "?branch=main&event=workflow_dispatch&status=success&per_page=20"))
    for candidate in result.get("workflow_runs", []):
        run_id = candidate.get("id")
        if type(run_id) is not int or run_id <= 0:
            continue
        # Independently fetch the precise selected run; never trust a branch
        # artifact, an arbitrary provided URL, or the old pre-Phase-13 run.
        run = json.loads(checked("api", f"repos/{REPO}/actions/runs/{run_id}"))
        head = run.get("head_sha", "")
        if (run.get("id") != run_id or run.get("workflow_id") != workflow_id
                or run.get("path") != WORKFLOW_PATH or run.get("event") != "workflow_dispatch"
                or run.get("head_branch") != "main" or run.get("status") != "completed"
                or run.get("conclusion") != "success" or not re.fullmatch(r"[0-9a-f]{40}", head)):
            continue
        comparison = json.loads(checked("api", f"repos/{REPO}/compare/{head}...{sha}"))
        if (comparison.get("status") not in ("ahead", "identical")
                or comparison.get("merge_base_commit", {}).get("sha") != head):
            continue
        jobs = json.loads(checked("api", f"repos/{REPO}/actions/runs/{run_id}/jobs?per_page=100"))
        required = {"Confirm first-release bootstrap", "Bootstrap candidate (windows-x64)",
                    "Bootstrap candidate (macos-arm64)", "Independently verify bootstrap baseline"}
        succeeded = {job.get("name") for job in jobs.get("jobs", [])
                     if job.get("status") == "completed" and job.get("conclusion") == "success"}
        if not required <= succeeded:
            continue
        return str(run_id)
    raise RuntimeError("No verified 0.1.1 bootstrap baseline. Run Axon signed bootstrap baseline on main.")


def fetch(destination: Path):
    if os.environ.get("GITHUB_REPOSITORY") != REPO or os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise RuntimeError("Production baseline retrieval is main-only.")
    if destination.exists():
        raise FileExistsError("Baseline destination already exists.")
    result = gh("api", f"repos/{REPO}/releases/latest")
    if result.returncode == 0:
        release = json.loads(result.stdout)
        tag = release.get("tag_name", "")
        # A Windows-only stable may be the repository's first published full
        # release. Never treat it as a dual-platform baseline, nor fall back
        # if a real dual stable exists.
        if isinstance(tag, str) and tag.startswith("windows-v") and VERSION.fullmatch(tag[8:]):
            from stable_release import prior_version
            if prior_version(REPO) is not None:
                raise RuntimeError("Windows Latest conflicts with dual stable history.")
            run_id = select_bootstrap_run()
            checked("run", "download", run_id, "--repo", REPO, "--name", ARTIFACT, "--dir", str(destination))
            if json.loads((destination / "latest.json").read_text(encoding="utf-8")).get("version") != BASELINE_VERSION:
                raise ValueError("Unexpected unpublished bootstrap version.")
            return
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
    run_id = select_bootstrap_run()
    checked("run", "download", run_id, "--repo", REPO,
            "--name", ARTIFACT, "--dir", str(destination))
    manifest = json.loads((destination / "latest.json").read_text(encoding="utf-8"))
    if manifest.get("version") != BASELINE_VERSION:
        raise ValueError("Unexpected unpublished bootstrap version.")
    # The downstream verifier re-authenticates both payloads and signed version
    # metadata and pins bytes before either native installer can execute.
    print(f"Retrieved protected bootstrap {BASELINE_VERSION} from run {run_id}; independent verification required.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-bootstrap"]:
        require_unpublished_bootstrap()
    elif len(sys.argv) == 2:
        fetch(Path(sys.argv[1]))
    else:
        raise SystemExit("Usage: fetch_upgrade_baseline.py DESTINATION | --check-bootstrap")
