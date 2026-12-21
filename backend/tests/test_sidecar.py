"""Actual subprocess launch/loopback authentication and EOF shutdown."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading

import httpx


def test_sidecar_binds_loopback_and_parent_eof_stops(tmp_path):
    # Override workspace safely for the subprocess without touching repository
    # data. Invoke the module with an isolated app factory via temporary script.
    env = dict(os.environ, SESSION_TOKEN=secrets.token_urlsafe(32), PYTHONUTF8="1", AXON_DISABLE_MODEL_SETTINGS="1")
    backend = Path(__file__).resolve().parents[1]
    script = (
        "from pathlib import Path; import app.sidecar as sidecar; "
        "from app.main import create_app; import sys; "
        "sidecar.create_app=lambda **kw: create_app(workspace_root=Path(sys.argv[1]), **kw); "
        "raise SystemExit(sidecar.main())"
    )
    child = subprocess.Popen([sys.executable, "-c", script, str(tmp_path)], cwd=backend,
                             env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
    output = queue.Queue()
    reader = threading.Thread(target=lambda: output.put(child.stdout.readline()), daemon=True)
    reader.start()
    try:
        raw = output.get(timeout=30)
        ready = json.loads(raw)
        assert set(ready) == {"port"} and 0 < ready["port"] < 65536
        base = f"http://127.0.0.1:{ready['port']}"
        with httpx.Client(trust_env=False, timeout=5) as client:
            assert client.get(base + "/health").json()["runtime_ready"]
            assert client.get(base + "/api/skills").status_code == 401
            assert client.get(base + "/api/skills", headers={"Authorization": "Bearer " + env["SESSION_TOKEN"]}).status_code == 200
        assert env["SESSION_TOKEN"].encode() not in raw
        child.stdin.close()
        assert child.wait(timeout=15) == 0
        assert child.stdout.read() == b""
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
        if not child.stdin.closed:
            child.stdin.close()
        child.stdout.close()


def test_sidecar_refuses_missing_token():
    env = dict(os.environ)
    env.pop("SESSION_TOKEN", None)
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-m", "app.sidecar"], cwd=backend, env=env,
                            input=b"", capture_output=True, timeout=15)
    assert result.returncode == 2
    assert not result.stdout
