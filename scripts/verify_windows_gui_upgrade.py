"""Exercise the installed desktop GUI, Tauri network updater and retained data.

The test uses the actual installed WebView2 page via loopback CDP. No invoke
mock, updater subprocess replacement, manual relaunch, or production secret.
Only the isolated fixtures built by build_windows_gui_fixture.py may run.
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid

import smoke_installer_runtime as smoke
import verify_native_upgrade as native
from build_windows_gui_fixture import DEBUG_PORT, IDENTIFIER, LOOPBACK, NEW, OLD, PRIOR_SOURCE

ARCH = "windows-x64"
ASSET = "Axon-windows-x64.exe"
CHECKS = frozenset({"detected", "consent", "tamper_rejected", "wrong_version_rejected",
                    "interruption_rejected", "native_download_install", "automatic_restart",
                    "no_downgrade", "candidate_channel_verified", "wrong_channel_rejected", "workspace_preserved", "checkpoint_preserved",
                    "artifact_preserved", "ssh_preserved", "audit_preserved"})
REPORT_KIND = "windows-real-gui-upgrade-v1"


def fixture_identity(sha):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected exact source SHA")
    return {"source_sha": sha, "previous_source": PRIOR_SOURCE, "previous_version": OLD,
            "candidate_version": NEW, "kind": "isolated-gui-fixture-v1"}


def prepare(root, plan, sha):
    if native.read_json(root / "fixture.json") != fixture_identity(sha):
        raise ValueError("Fixture identity mismatch")
    key = (root / "test-only.pub").read_text(encoding="ascii")
    result = native.prepare_plan(root / "previous", root / "candidate", key, ARCH)
    native.require(result["previous"]["version"] == OLD and result["candidate"]["version"] == NEW,
                   "Wrong GUI fixture versions")
    native.write_json(plan, {"identity": fixture_identity(sha), "plan": result})


def check_fixture(root, plan, sha):
    doc = native.read_json(plan)
    native.require(set(doc) == {"identity", "plan"} and doc["identity"] == fixture_identity(sha)
                   and native.read_json(root / "fixture.json") == doc["identity"], "Wrong GUI plan identity")
    key = (root / "test-only.pub").read_text(encoding="ascii")
    native.require(native.check_plan(doc["plan"], root / "previous", root / "candidate", key, ARCH)
                   == (OLD, NEW), "GUI plan must pin the two real signed versions")
    return doc


def validate_gui_report(report, plan, sha):
    """Publisher checks exact same-run evidence and all required observations."""
    expected = {"schema": 1, "kind": REPORT_KIND, "source_sha": sha, "platform": ARCH,
                "previous_version": OLD, "candidate_version": NEW,
                "plan_sha256": native.digest(plan), "passed": True,
                "checks": {name: True for name in sorted(CHECKS)}}
    native.require(native.read_json(report) == expected, "Missing or invalid real GUI acceptance report")
    doc = native.read_json(plan)
    native.require(doc.get("identity") == fixture_identity(sha), "GUI plan is not tied to this source")
    native.require(doc.get("plan", {}).get("previous", {}).get("version") == OLD and
                   doc.get("plan", {}).get("candidate", {}).get("version") == NEW,
                   "GUI plan version mismatch")


class Feed:
    def __init__(self, root):
        self.root = root
        self.mode = "none"
        self.downloads = []
        self.completed = []
        self.manifests = []
        self.lock = threading.Lock()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                # Never log authorization headers, token or request contents.
                pass

            def do_GET(self):
                with owner.lock:
                    mode = owner.mode
                version = "0.2.1" if mode in {"wrong-version", "candidate-wrong-version", "wrong-channel"} else OLD if mode == "downgrade" else NEW
                prefix = "windows-v" if mode in {"downgrade", "candidate-wrong-version"} else "v"
                route = f"/download/{prefix}{version}/{ASSET}"
                folder = root / ("previous" if mode == "downgrade" else "candidate")
                if self.path == "/latest.json":
                    with owner.lock:
                        owner.manifests.append(mode)
                    if mode == "none":
                        self.send_response(204)
                        self.end_headers()
                        return
                    manifest = {"version": version, "platforms": {"windows-x86_64": {
                        "url": LOOPBACK.rstrip("/") + route,
                        "signature": (folder / (ASSET + ".sig")).read_text(encoding="ascii").strip()}}}
                    payload = json.dumps(manifest).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                if self.path != route or mode == "none":
                    self.send_error(404)
                    return
                with owner.lock:
                    owner.downloads.append(mode)
                binary = folder / ASSET
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(binary.stat().st_size))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    with binary.open("rb") as stream:
                        if mode == "interruption":
                            self.wfile.write(stream.read(65536))
                            self.wfile.flush()
                            with owner.lock:
                                owner.completed.append(mode)
                            self.close_connection = True
                            return
                        if mode == "tamper":
                            self.wfile.write(bytes([stream.read(1)[0] ^ 1]))
                        shutil.copyfileobj(stream, self.wfile, 256 * 1024)
                        self.wfile.flush()
                        with owner.lock:
                            owner.completed.append(mode)
                except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                    # An intentionally interrupted/rejected request may close.
                    pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 18765), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)

    def choose(self, mode):
        with self.lock:
            self.mode = mode

    def observed(self, mode):
        with self.lock:
            return mode in self.downloads and mode in self.manifests and mode in self.completed


def pids(executable):
    # Process identity is matched by absolute installation path, not process name alone.
    code = ("$ErrorActionPreference='Stop'; Get-CimInstance Win32_Process "
            "| Where-Object {$_.ExecutablePath -eq $env:AXON_GUI_EXE} "
            "| ForEach-Object {$_.ProcessId}")
    out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", code],
                         env={**os.environ, "AXON_GUI_EXE": str(executable)},
                         check=True, capture_output=True, text=True, timeout=30).stdout
    return {int(line.strip()) for line in out.splitlines() if line.strip().isdigit()}


def eventually(fn, timeout, label):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = fn()
        if result:
            return result
        time.sleep(0.5)
    raise RuntimeError(label)


def is_local_page(url):
    try:
        origin = urllib.parse.urlsplit(url)
        return (origin.scheme, origin.netloc) in {
            ("http", "tauri.localhost"), ("tauri", "localhost")}
    except ValueError:
        return False


def connect_page(playwright, process=None):
    # Only the detached fixture has WebView2 environment-options CDP flags.
    # Probe the local endpoint without proxies; do not log URLs, IPC or tokens.
    endpoint = f"http://127.0.0.1:{DEBUG_PORT}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    browser = None
    diagnostic = "not ready"
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"Installed GUI exited before CDP: code={process.returncode}")
        try:
            with opener.open(endpoint + "/json/list", timeout=2) as response:
                targets = json.loads(response.read(1024 * 1024))
            local = [t for t in targets if t.get("type") == "page"
                     and is_local_page(t.get("url", ""))]
            diagnostic = f"CDP reachable: {len(targets)} targets, {len(local)} local pages"
            if len(local) == 1:
                if browser is None or not browser.is_connected():
                    browser = playwright.chromium.connect_over_cdp(endpoint, timeout=5000)
                pages = [p for ctx in browser.contexts for p in ctx.pages if is_local_page(p.url)]
                diagnostic += f", {len(pages)} attached local pages"
                if len(pages) == 1:
                    pages[0].locator(".app-shell").wait_for(timeout=60000)
                    return browser, pages[0]
        except Exception as exc:
            diagnostic = f"{diagnostic.split(';', 1)[0]}; {type(exc).__name__}"
        time.sleep(0.5)
    raise RuntimeError(f"Real installed WebView2 did not expose its GUI ({diagnostic})")


def backend(page, stage, scratch):
    # Read the actual application's native-issued connection; never replace
    # the IPC bridge. Credentials stay in memory and are not printed.
    cfg = page.evaluate("() => window.__TAURI_INTERNALS__.invoke('backend_connection')")
    url = urllib.parse.urlsplit(cfg["base_url"])
    native.require(url.scheme == "http" and url.hostname == "127.0.0.1"
                   and url.port and not url.username and not url.password, "Unexpected backend origin")
    session = smoke.RuntimeSession(stage, scratch, cfg["session_token"], url.port)
    session.request("/api/skills")
    return session


def dismiss_onboarding(page):
    later = page.get_by_role("button", name="Set up later", exact=True)
    if later.is_visible():
        later.click(timeout=60000)
        page.get_by_role("dialog", name="SSH setup").wait_for(state="hidden", timeout=30000)


def ready(page):
    page.get_by_text(re.compile(r"^(Authenticated local backend|已驗證的本機後端)$")).wait_for(timeout=60000)
    page.locator(".ssh-trigger:not([disabled])").wait_for(timeout=60000)
    # The first start auto-opens SSH onboarding. Wait for and dismiss that
    # modal before changing preferences or interacting with the updater.
    dismiss_onboarding(page)
    page.locator("#language").select_option("en", timeout=30000)


def dialog(page):
    page.get_by_role("button", name=re.compile(r"^(Updates|Update(?: available:)? 0\.)")).click(timeout=30000)
    control = page.get_by_role("dialog", name="Axon updates")
    control.wait_for(timeout=15000)
    return control


def click_check(control, version):
    control.get_by_role("button", name="Check for updates", exact=True).click(timeout=30000)
    control.get_by_text(f"A new version is available: {version}", exact=True).wait_for(timeout=45000)


def consent(page, control, version, accepted):
    def handle(d):
        if d.type == "confirm" and version in d.message:
            accepted.append(version)
            d.accept()
        else:
            d.dismiss()
    page.once("dialog", handle)
    control.get_by_role("button", name="Install update", exact=True).click(timeout=30000)


def exercise(root, plan, report, sha):
    # Import only on the real Windows job. Offline unit tests the policy.
    from playwright.sync_api import sync_playwright
    scratch_root = native.hosted_root()
    native.require(native.current_platform() == ARCH, "GUI upgrade requires Windows x64")
    check_fixture(root, plan, sha)
    plan_hash = native.digest(plan)
    native.require(not report.exists(), "Report already exists")
    data = Path(os.environ["APPDATA"]) / IDENTIFIER
    ssh_home = Path(os.environ["LOCALAPPDATA"])
    native.require(not data.exists() and not (ssh_home / "Axon/ssh").exists(),
                   "GUI acceptance requires a clean disposable profile")
    with tempfile.TemporaryDirectory(prefix="Axon GUI ", dir=scratch_root) as td:
        scratch = Path(td)
        (scratch / "tmp").mkdir()
        destination = scratch / "Axon"
        runtime, executable = native.windows_install(root / "previous", destination, OLD)
        old_digest = native.digest(executable)
        native.require(not pids(executable), "Installer unexpectedly started Axon")
        with socket.socket() as probe:
            probe.settimeout(1)
            native.require(probe.connect_ex(("127.0.0.1", DEBUG_PORT)) != 0,
                           "Fixture debugging port already in use")
        env = {**os.environ, "AXON_EMBED_ALLOW_DOWNLOAD": "0", "AXON_DISABLE_MODEL_SETTINGS": "1",
               "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
               "NO_PROXY": "127.0.0.1,localhost"}
        env.pop("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", None)
        # Never inherit credentials from a runner environment.
        for key in list(env):
            if key.endswith(("_API_KEY", "_TOKEN", "_PRIVATE_KEY", "_PRIVATE_KEY_PASSWORD")):
                env.pop(key, None)
        accepted = []
        with Feed(root) as feed, sync_playwright() as playwright:
            process = subprocess.Popen([str(executable)], env=env, cwd=destination,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                browser, page = connect_page(playwright, process)
                ready(page)
                first = backend(page, runtime, scratch)
                workspace = data / "workspace"
                database = workspace / "axon.sqlite"
                native.require(database.is_file(), "Actual desktop backend did not create isolated workspace")
                (workspace / smoke.SOURCE).write_text(smoke.CONTENTS, encoding="utf-8")
                (workspace / smoke.PROJECT).write_bytes(b"Existing GUI upgrade fixture.\n")
                first.action("initialize")
                first.action("enable_github")
                keys = first.action("finish")
                native.require(keys["completed"], "SSH fixture onboarding did not complete")
                thread = str(uuid.uuid4())
                state = first.create_checkpoint(thread)
                artifact_path = state["artifacts"][0]["rel_path"]
                artifact = first.artifact(artifact_path)
                native.require(smoke.CONTENTS.strip().encode() in artifact, "Missing real Reader artifact")
                audit = smoke.audit_snapshot(database)
                identities = native.ssh_identity_snapshot(ssh_home)
                dismiss_onboarding(page)
                control = dialog(page)
                control.get_by_text(f"Installed version: {OLD}", exact=True).wait_for(timeout=30000)
                # Keep initial version alive and all user data intact through
                # each real failed download, then use the same GUI to retry.
                def assert_preserved(session):
                    smoke.check_preserved_state(state, session.state(thread), keys,
                                                json.loads(session.request("/api/ssh/status")))
                    native.require(session.artifact(artifact_path) == artifact, "Existing artifact changed")
                    native.require((workspace / smoke.SOURCE).read_text(encoding="utf-8") == smoke.CONTENTS
                                   and (workspace / smoke.PROJECT).read_bytes() == b"Existing GUI upgrade fixture.\n",
                                   "Existing workspace changed")
                    native.require(smoke.audit_snapshot(database) == audit, "Existing audit history changed")
                    native.require(native.ssh_identity_snapshot(ssh_home) == identities, "Existing SSH key bytes changed")
                for mode, version in (("tamper", NEW), ("wrong-version", "0.2.1"), ("interruption", NEW)):
                    feed.choose(mode)
                    click_check(control, version)
                    consent(page, control, version, accepted)
                    control.get_by_text("Update download or verification failed. Check again to retry. Existing user data was not modified.",
                                        exact=True).wait_for(timeout=240000)
                    native.require(eventually(lambda: feed.observed(mode), 10, "Updater transfer was not observed") and process.poll() is None
                                   and native.digest(executable) == old_digest
                                   and native.windows_exe_version(executable) == OLD,
                                   "Negative case did not exercise the updater or changed the installed app")
                    assert_preserved(first)
                    print(f"Real GUI rejected {mode}; old application and retained data unchanged.", flush=True)
                feed.choose("valid")
                click_check(control, NEW)
                consent(page, control, NEW, accepted)
                # The actual Tauri updater must terminate old process, install
                # signed bytes and restart. Never manually launch the new app.
                eventually(lambda: process.poll() is not None, 300, "Old GUI did not exit for installation")
                eventually(lambda: bool(pids(executable) - {process.pid}), 300, "Updater did not automatically restart")
                native.require(eventually(lambda: feed.observed("valid"), 10, "Valid update transfer not observed") and native.digest(executable) != old_digest
                               and native.windows_exe_version(executable) == NEW,
                               "Installed executable was not replaced by the signed new version")
                feed.choose("none")
                browser2, page2 = connect_page(playwright)
                ready(page2)
                second = backend(page2, runtime, scratch)
                second.request("/api/skills", token=first.token, expected=401)
                control2 = dialog(page2)
                control2.get_by_text(f"Installed version: {NEW}", exact=True).wait_for(timeout=30000)
                assert_preserved(second)
                feed.choose("downgrade")
                control2.get_by_role("button", name="Check for updates", exact=True).click(timeout=30000)
                control2.get_by_text("Axon is up to date.", exact=True).wait_for(timeout=45000)
                native.require("downgrade" in feed.manifests and "downgrade" not in feed.downloads
                               and not control2.get_by_role("button", name="Install update", exact=True).is_enabled(),
                               "Downgrade was not rejected by the new GUI")
                # The installed candidate must itself use the Windows namespace,
                # not just display a successful historical upgrade.
                feed.choose("wrong-channel")
                control2.get_by_role("button", name="Check for updates", exact=True).click(timeout=30000)
                control2.get_by_text("Cannot check for updates right now. Please retry.", exact=True).wait_for(timeout=45000)
                native.require("wrong-channel" in feed.manifests and "wrong-channel" not in feed.downloads
                               and not control2.get_by_role("button", name="Install update", exact=True).is_enabled(),
                               "New GUI accepted the wrong channel namespace")
                feed.choose("candidate-wrong-version")
                click_check(control2, "0.2.1")
                consent(page2, control2, "0.2.1", accepted)
                control2.get_by_text("Update download or verification failed. Check again to retry. Existing user data was not modified.",
                                     exact=True).wait_for(timeout=240000)
                native.require(eventually(lambda: feed.observed("candidate-wrong-version"), 10, "Candidate transfer not observed")
                               and native.windows_exe_version(executable) == NEW,
                               "New GUI did not reject wrong signed version")
                assert_preserved(second)
                native.require(accepted == [NEW, "0.2.1", NEW, NEW, "0.2.1"], "Missing real GUI consent observations")
                print("Real GUI update, automatic restart, downgrade rejection and retained data passed.", flush=True)
            finally:
                # Only terminate processes from the disposable installation path.
                for pid in pids(executable):
                    subprocess.run(["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                                   capture_output=True, timeout=30)
                process.wait(timeout=30)
    native.require(native.digest(plan) == plan_hash, "GUI plan changed during execution")
    native.write_json(report, {"schema": 1, "kind": REPORT_KIND, "source_sha": sha,
                              "platform": ARCH, "previous_version": OLD, "candidate_version": NEW,
                              "plan_sha256": plan_hash, "passed": True,
                              "checks": {name: True for name in sorted(CHECKS)}})
    validate_gui_report(report, plan, sha)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "test"))
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    sha = os.environ["GITHUB_SHA"]
    if args.action == "prepare":
        prepare(args.fixture, args.plan, sha)
    else:
        if args.report is None:
            parser.error("test requires --report")
        exercise(args.fixture, args.plan, args.report, sha)


if __name__ == "__main__":
    main()
