"""Smoke-test trusted staged/installed runtime with disposable, persistent user data.

By default relaunch the *same* runtime. An optional previous-runtime path tests
backend data compatibility across two trusted payloads, not native updater
installation or GUI behavior. Never use a real user's home, settings or files.
"""
from contextlib import closing, contextmanager
from pathlib import Path
import argparse
import json
import os
import queue
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid

STAGE = Path(__file__).resolve().parents[1] / "src-tauri" / "installer-runtime"
SOURCE = "documents/phase13-smoke.txt"
PROJECT = "projects/preserved-smoke.txt"
CONTENTS = "Phase 13 fixture. Preserve this local document after relaunch.\n"
PROMPT = "Summarize the Phase 13 fixture."
# Run the client with the installed Python and its locked websockets dependency.
# No package installation is needed. Explicit local Reader source + gemini_only
# yields an extractive result without invoking a model (see ReaderService).
_WS_CLIENT = """
import json, os, sys, time
sys.path.insert(0, sys.argv[1])
try:
    from websockets.sync.client import connect
    deadline = time.monotonic() + 90
    with connect(os.environ["AXON_SMOKE_WS"], proxy=None, open_timeout=10, close_timeout=2) as ws:
        ws.send(os.environ["AXON_SMOKE_REQUEST"])
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            event = json.loads(ws.recv(timeout=remaining))
            kind = event["event_type"]
            if kind == "done":
                raise SystemExit(0 if event["payload"].get("status") == "completed" else 12)
            if kind in ("error", "cancelled", "hitl_required"):
                raise SystemExit({"error": 13, "cancelled": 14, "hitl_required": 15}[kind])
except TimeoutError:
    raise SystemExit(10)
except Exception:
    # No raw exception messages, URLs, credentials, or event payloads.
    raise SystemExit(11)
"""
_WS_FAILURE = {
    10: "deadline", 11: "transport_or_import", 12: "unexpected_done_status",
    13: "error_event", 14: "cancelled_event", 15: "approval_event",
}
_SAFE_STATES = {"running", "completed", "failed", "cancelled", "rejected", "awaiting_approval"}
_SAFE_READER_EVENTS = {"reader_ingest", "reader_retrieval", "reader", "supervisor"}
_SAFE_OUTCOMES = {"started", "completed", "failed", "vector", "lexical_fallback",
                  "explicit_reader", "invalid_or_unavailable"}


def require(value, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def runtime_paths(stage: Path) -> tuple[Path, Path]:
    manifest = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))
    executable = Path(manifest["python"])
    require(manifest.get("format") == 1 and not executable.is_absolute()
            and executable.parts and executable.parts[0] == "python"
            and ".." not in executable.parts, "Invalid packaged runtime manifest.")
    return stage / executable, stage / "bootstrap.py"


def isolated_environment(root: Path, token: str) -> dict[str, str]:
    # Whitelist only the OS values needed by the interpreter and native SSH.
    # Do not pass model/GitHub/API/signing credentials, proxy or app variables.
    allowed = ("SystemRoot", "WINDIR", "SystemDrive", "ComSpec", "USERNAME",
               "USERDOMAIN", "COMPUTERNAME", "ProgramData", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env.update({key: str(root / "tmp") for key in ("TEMP", "TMP", "TMPDIR")})
    env.update({key: str(root) for key in ("HOME", "LOCALAPPDATA", "USERPROFILE", "APPDATA")})
    env.update({"PATH": "", "SESSION_TOKEN": token,
                "AXON_DESKTOP_DATA_DIR": str(root / "data"),
                "AXON_EMBED_ALLOW_DOWNLOAD": "0", "AXON_DISABLE_MODEL_SETTINGS": "1", "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1", "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_DATA_HOME": str(root / "share"), "XDG_CACHE_HOME": str(root / "cache")})
    return env


class RuntimeSession:
    def __init__(self, stage: Path, root: Path, token: str, port: int):
        self.stage, self.root, self.token = stage, root, token
        self.base = f"http://127.0.0.1:{port}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, path: str, *, payload=None, token=None, expected=200) -> bytes:
        headers = {"Authorization": f"Bearer {self.token if token is None else token}"}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode()
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with self.opener.open(request, timeout=15) as response:
                require(response.status == expected, "Unexpected smoke-test response status.")
                return response.read(2 * 1024 * 1024)
        except urllib.error.HTTPError as exc:
            # Do not include token-bearing URLs or response bodies in CI logs.
            if exc.code == expected:
                return b""
            raise RuntimeError(f"Unexpected smoke-test HTTP status {exc.code}.") from None
        except urllib.error.URLError:
            raise RuntimeError("Packaged runtime HTTP request failed.") from None

    def action(self, name: str) -> dict:
        return json.loads(self.request("/api/ssh/action", payload={"action": name}))

    def state(self, thread_id: str) -> dict:
        return json.loads(self.request(f"/api/threads/{thread_id}/state"))

    def artifact(self, relative: str) -> bytes:
        query = urllib.parse.urlencode({"path": relative, "token": self.token})
        return self.request("/api/files?" + query)

    def create_checkpoint(self, thread_id: str) -> dict:
        executable, _ = runtime_paths(self.stage)
        env = isolated_environment(self.root, self.token)
        env["AXON_SMOKE_WS"] = self.base.replace("http://", "ws://") + "/ws/agent?" + urllib.parse.urlencode({"token": self.token})
        env["AXON_SMOKE_REQUEST"] = json.dumps({
            "action": "run", "thread_id": thread_id, "prompt": PROMPT,
            "mode": "gemini_only", "active_skills": [], "attachments": [SOURCE],
        })
        try:
            result = subprocess.run([str(executable), "-I", "-B", "-c", _WS_CLIENT,
                                     str(self.stage / "packages")], env=env, cwd=self.root,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=110)
            failure = _WS_FAILURE.get(result.returncode, "client_exit") if result.returncode else None
        except subprocess.TimeoutExpired:
            failure = "client_process_deadline"
        if failure is not None:
            # Limit diagnostics to a fixed category and allowlisted checkpoint/
            # audit labels. Never print user text, event bodies or credentials.
            status = "unavailable"
            stages = []
            try:
                observed = self.state(thread_id).get("status")
                if isinstance(observed, str) and observed in _SAFE_STATES:
                    status = observed
                with closing(sqlite3.connect(self.root / "data" / "workspace" / "axon.sqlite", timeout=2)) as db:
                    stages = [event + ":" + outcome for event, outcome in db.execute(
                        "SELECT event,outcome FROM axon_audit WHERE thread_id=? ORDER BY id DESC LIMIT 12",
                        (thread_id,)) if event in _SAFE_READER_EVENTS and outcome in _SAFE_OUTCOMES]
            except Exception:
                pass
            raise RuntimeError(f"Offline installed Reader did not complete ({failure}, state={status}, "
                               f"stages={','.join(reversed(stages)) or 'unavailable'}).")
        state = self.state(thread_id)
        require(state["status"] == "completed" and len(state["artifacts"]) == 1,
                "Installed Reader did not persist a complete checkpoint and artifact.")
        return state


@contextmanager
def session(stage: Path, root: Path):
    executable, bootstrap = runtime_paths(stage)
    token = secrets.token_hex(32)
    p = subprocess.Popen([str(executable), "-I", "-B", "-u", str(bootstrap)],
                         env=isolated_environment(root, token), cwd=root,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True)
    try:
        output = queue.Queue()
        threading.Thread(target=lambda: output.put(p.stdout.readline(129)), daemon=True).start()
        ready = json.loads(output.get(timeout=50))
        port = ready.get("port")
        require(set(ready) == {"port"} and type(port) is int and 0 < port <= 65535,
                "Packaged runtime did not publish bounded loopback readiness.")
        connected = RuntimeSession(stage, root, token, port)
        connected.request("/api/skills")
        yield connected
        p.stdin.close()
        require(p.wait(timeout=20) == 0, "Packaged runtime graceful shutdown failed.")
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stdin.close()
        p.stdout.close()


def audit_snapshot(database: Path) -> tuple:
    require(database.is_file(), "Persistent workspace database missing.")
    with closing(sqlite3.connect(database)) as db:
        require(db.execute("PRAGMA quick_check").fetchone() == ("ok",),
                "Persistent workspace database integrity check failed.")
        return tuple(db.execute("SELECT id,thread_id,event,outcome FROM axon_audit ORDER BY id"))


def check_preserved_state(previous: dict, current: dict, previous_keys: dict, current_keys: dict) -> None:
    for name in ("thread_id", "status", "mode", "messages", "artifacts", "final_answer", "seq_id"):
        require(name in previous and previous[name] == current.get(name),
                f"Existing thread state changed after relaunch ({name}).")
    require(current_keys.get("initialized") is True and current_keys.get("completed") is True,
            "SSH onboarding completion was lost.")
    for name in ("remote_public_key", "github_public_key"):
        require(bool(previous_keys.get(name)) and previous_keys[name] == current_keys.get(name),
                "Existing SSH identity changed after relaunch.")


def smoke(stage: Path, previous_stage: Path | None = None) -> None:
    stage = stage.resolve(strict=True)
    old_stage = previous_stage.resolve(strict=True) if previous_stage else stage
    with tempfile.TemporaryDirectory(prefix="Axon user data ") as td:
        root = Path(td).resolve()
        (root / "tmp").mkdir()
        workspace = root / "data" / "workspace"
        database = workspace / "axon.sqlite"
        thread = str(uuid.uuid4())
        with session(old_stage, root) as first:
            require(database.is_file(), "Packaged runtime did not create private workspace.")
            (workspace / SOURCE).write_text(CONTENTS, encoding="utf-8")
            (workspace / PROJECT).write_bytes(b"Existing local project fixture.\n")
            initialized = first.action("initialize")
            require(initialized["initialized"] and initialized["github_public_key"] is None,
                    "Fresh disposable profile was not initialized correctly.")
            github = first.action("enable_github")
            require(bool(github["github_public_key"]) and github["github_public_key"] != initialized["remote_public_key"],
                    "Separate GitHub identity was not created.")
            keys = first.action("finish")
            require(keys["completed"], "SSH onboarding completion was not persisted.")
            state = first.create_checkpoint(thread)
            artifact_path = state["artifacts"][0]["rel_path"]
            artifact = first.artifact(artifact_path)
            require(CONTENTS.strip().encode() in artifact, "Reader artifact lacks original evidence.")
            previous_token = first.token
        before = audit_snapshot(database)
        require(bool(before), "Expected persisted audit history.")
        # Relaunch with new session token, same disposable HOME/data. With two
        # payloads supplied, this also checks backend data-schema compatibility.
        with session(stage, root) as second:
            second.request("/api/skills", token=previous_token, expected=401)
            recovered = second.state(thread)
            recovered_keys = json.loads(second.request("/api/ssh/status"))
            check_preserved_state(state, recovered, keys, recovered_keys)
            require(second.artifact(artifact_path) == artifact,
                    "Existing Reader output changed after relaunch.")
            require((workspace / SOURCE).read_text(encoding="utf-8") == CONTENTS and
                    (workspace / PROJECT).read_bytes() == b"Existing local project fixture.\n",
                    "Existing workspace user files changed after relaunch.")
        require(audit_snapshot(database) == before, "Existing audit history changed after relaunch.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", type=Path, default=STAGE)
    parser.add_argument("--previous-runtime", type=Path,
                        help="Optional older trusted packaged runtime; backend compatibility only")
    args = parser.parse_args()
    smoke(args.runtime, args.previous_runtime)
    print("Packaged sidecar readiness, private workspace, SSH setup, EOF shutdown, and relaunch data preservation passed.")
    print("No native updater installation, publisher/notarization, or desktop GUI upgrade was certified.")


if __name__ == "__main__":
    main()
