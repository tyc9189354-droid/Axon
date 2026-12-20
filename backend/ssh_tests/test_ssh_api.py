"""Protected desktop onboarding API. No external SSH or system settings calls."""
from __future__ import annotations

import base64
import hashlib
import struct
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.main import create_app
from app.models.router import ModelRouter, MockLLM

TOKEN = "ssh-api-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
STATUS = "/api/ssh/status"
ACTION = "/api/ssh/action"


def make_host_key():
    # Public test fixture, not an actual host or user private credential.
    name = b"ssh-ed25519"
    data = struct.pack(">I", len(name)) + name + struct.pack(">I", 32) + bytes(range(32))
    return (
        f"ssh-ed25519 {base64.b64encode(data).decode('ascii')}",
        "SHA256:" + base64.b64encode(hashlib.sha256(data).digest()).decode("ascii").rstrip("="),
    )


def app_for(tmp_path, *, ssh=True):
    tmp_path = tmp_path.resolve()
    router = ModelRouter(local=MockLLM(["Not called by SSH setup"]))
    args = {"workspace_root": tmp_path / "workspace", "session_token": TOKEN, "router": router}
    if ssh:
        args["ssh_setup_root"] = tmp_path / "private-ssh"
    return create_app(**args)


def _post(client, action, **kwargs):
    return client.post(ACTION, headers=AUTH, json={"action": action, **kwargs})


def _snapshot(response):
    assert response.status_code == 200, response.text
    result = response.json()
    assert "private key" not in response.text.lower()
    assert "BEGIN OPENSSH PRIVATE KEY" not in response.text
    assert set(result) == {
        "platform", "initialized", "completed", "client_available", "remote_public_key",
        "github_public_key", "remote_profile", "server_status", "config_path",
    }
    assert response.headers.get("cache-control") == "no-store"
    return result


def test_ssh_api_absent_without_native_setup(tmp_path):
    with TestClient(app_for(tmp_path, ssh=False)) as client:
        assert client.get(STATUS, headers=AUTH).status_code == 404
        assert _post(client, "initialize").status_code == 404
    assert not (tmp_path / "private-ssh").exists()


def test_ssh_routes_require_bearer_and_exact_origin(tmp_path):
    with TestClient(app_for(tmp_path)) as client:
        for headers in (
            {},
            {"Authorization": "Bearer wrong"},
            {"Authorization": "Bearer " + TOKEN + " "},
            {"Authorization": TOKEN},
        ):
            assert client.get(STATUS, headers=headers).status_code == 401
            assert client.post(ACTION, headers=headers, json={"action": "initialize"}).status_code == 401
        assert client.get(f"{STATUS}?token={TOKEN}").status_code == 401
        assert client.post(f"{ACTION}?token={TOKEN}", json={"action": "initialize"}).status_code == 401
        duplicate = [("Authorization", f"Bearer {TOKEN}")] * 2
        assert client.get(STATUS, headers=duplicate).status_code == 401
        for origin in ("https://evil.example", "http://localhost:1420.evil.example", "null"):
            headers = {**AUTH, "Origin": origin}
            assert client.get(STATUS, headers=headers).status_code == 403
            assert client.post(ACTION, headers=headers, json={"action": "initialize"}).status_code == 403
        headers = {**AUTH, "Origin": "http://localhost:1420"}
        _snapshot(client.get(STATUS, headers=headers))
        before = client.options(ACTION, headers={
            "Origin": "http://localhost:1420",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        assert before.status_code == 200
        assert before.headers.get("access-control-allow-origin") == "http://localhost:1420"
        after = client.options(ACTION, headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        assert after.status_code >= 400
        assert "access-control-allow-origin" not in after.headers
        assert not _snapshot(client.get(STATUS, headers=AUTH))["initialized"]


@pytest.mark.parametrize("body", [
    {},
    {"action": "unknown"},
    {"action": "initialize", "command": "not accepted"},
    {"action": "initialize", "private_key": "do not accept"},
    {"action": "initialize", "host": "not accepted"},
    {"action": "initialize", "padding": "x" * 40_000},
    {"action": "save_remote", "host": "bad host", "user": "user", "port": 22,
     "host_key": "bad", "fingerprint": "bad"},
])
def test_ssh_body_rejects_unexpected_input_without_initializing(tmp_path, body):
    with TestClient(app_for(tmp_path)) as client:
        result = client.post(ACTION, headers=AUTH, json=body)
        assert result.status_code in (400, 409, 413, 422), result.text
        assert not _snapshot(client.get(STATUS, headers=AUTH))["initialized"]


def test_ssh_real_keys_opt_in_profile_and_completion_after_restart(tmp_path):
    key, fingerprint = make_host_key()
    with TestClient(app_for(tmp_path)) as client:
        initial = _snapshot(client.get(STATUS, headers=AUTH))
        assert initial["client_available"], "OpenSSH client required by this CI job"
        assert not initial["initialized"] and not initial["completed"]
        assert initial["remote_public_key"] is None and initial["github_public_key"] is None
        assert initial["config_path"] is None

        initialized = _snapshot(_post(client, "initialize"))
        assert initialized["initialized"]
        remote_key = initialized["remote_public_key"]
        assert remote_key.startswith("ssh-ed25519 ")
        assert initialized["github_public_key"] is None
        assert _snapshot(_post(client, "initialize"))["remote_public_key"] == remote_key

        profile = {
            "host": "host.invalid", "user": "axonuser", "port": 2222,
            "host_key": key, "fingerprint": fingerprint,
        }
        for invalid in (
            {"fingerprint": "SHA256:" + "A" * 43},
            {"host": "-oProxyCommand=bad"},
            {"host": "host.invalid\nUserKnownHostsFile /tmp/bad"},
            {"user": "user@host.invalid"},
            {"port": 0},
            {"port": 65536},
            {"port": "22"},
            {"host_key": "ssh-ed25519 not-base64"},
        ):
            response = _post(client, "save_remote", **{**profile, **invalid})
            assert response.status_code in (400, 409, 422), response.text
            assert _snapshot(client.get(STATUS, headers=AUTH))["remote_profile"] is None
        saved = _snapshot(_post(client, "save_remote", **profile))
        assert saved["remote_profile"] == {
            "host": "host.invalid", "user": "axonuser", "port": 2222, "fingerprint": fingerprint,
        }
        assert saved["github_public_key"] is None
        config_path = Path(saved["config_path"])
        assert config_path.parent == tmp_path.resolve() / "private-ssh"
        assert "Host axon-remote" in config_path.read_text(encoding="utf-8")
        assert "Host axon-github" not in config_path.read_text(encoding="utf-8")

        github = _snapshot(_post(client, "enable_github"))
        github_key = github["github_public_key"]
        assert github_key.startswith("ssh-ed25519 ")
        assert github_key.split()[1] != remote_key.split()[1]
        assert github["remote_public_key"] == remote_key
        assert github["config_path"] == saved["config_path"]
        config = config_path.read_text(encoding="utf-8")
        assert "Host axon-remote" in config and "Host axon-github" in config
        assert "StrictHostKeyChecking yes" in config
        assert _snapshot(_post(client, "enable_github"))["github_public_key"] == github_key

        # Private identity material stays outside the workspace media/file API.
        root = tmp_path / "private-ssh"
        private_files = [
            p for p in root.rglob("*") if p.is_file()
            and b"BEGIN OPENSSH PRIVATE KEY" in p.read_bytes()[:100]
        ]
        assert len(private_files) == 2
        for p in private_files:
            for relative in (f"../private-ssh/{p.relative_to(root).as_posix()}",
                             f"projects/{p.name}", str(p)):
                r = client.get("/api/files", params={"path": relative, "token": TOKEN})
                assert r.status_code in (400, 403, 404)
                assert "BEGIN OPENSSH PRIVATE KEY" not in r.text

        complete = _snapshot(_post(client, "finish"))
        assert complete["completed"]
        assert complete["remote_public_key"] == remote_key

    with TestClient(app_for(tmp_path)) as client:
        restored = _snapshot(client.get(STATUS, headers=AUTH))
        assert restored["completed"] and restored["initialized"]
        assert restored["remote_public_key"] == remote_key
        assert restored["github_public_key"] == github_key
        assert restored["remote_profile"] == saved["remote_profile"]
        assert restored["config_path"] == saved["config_path"]


def test_ssh_open_actions_are_authenticated_and_allowlisted(tmp_path, monkeypatch):
    from app.api import ssh_setup

    calls = []

    async def mock_open(action):
        calls.append(action)
        return {"ok": True, "message": "Test launch; no system change."}

    monkeypatch.setattr(ssh_setup, "_open_settings", mock_open)
    with TestClient(app_for(tmp_path)) as client:
        assert client.post(ACTION, json={"action": "open_github"}).status_code == 401
        for action in ("open_github", "open_server_settings"):
            rejected = _post(client, action, url="https://host.invalid/arbitrary")
            assert rejected.status_code == 400
            assert _post(client, action).json()["ok"] is True
        assert calls == ["open_github", "open_server_settings"]
        # Duplicate JSON fields and non-JSON content must never execute.
        duplicate = client.post(ACTION, headers={**AUTH, "Content-Type": "application/json"},
                                content='{"action":"open_github","action":"open_server_settings"}')
        assert duplicate.status_code == 400
        non_json = client.post(ACTION, headers=AUTH, data={"action": "open_github"})
        assert non_json.status_code == 415
        assert calls == ["open_github", "open_server_settings"]


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["win32", "darwin"])
async def test_native_settings_launch_fixed_os_destinations(platform, monkeypatch):
    """Simulate OS launch only; never touch real services, firewall or settings."""
    from types import SimpleNamespace
    from app.api import ssh_setup

    calls = []

    def capture_startfile(uri):
        calls.append(uri)

    def capture_run(argv, **kwargs):
        calls.append(argv)
        assert kwargs["timeout"] == 5
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(ssh_setup.sys, "platform", platform)
    monkeypatch.setattr(ssh_setup.os, "startfile", capture_startfile, raising=False)
    monkeypatch.setattr(ssh_setup.subprocess, "run", capture_run)
    assert (await ssh_setup._open_settings("open_github"))["ok"]
    assert (await ssh_setup._open_settings("open_server_settings"))["ok"]
    if platform == "win32":
        assert calls == ["https://github.com/settings/keys", "ms-settings:optionalfeatures"]
    else:
        assert calls == [
            ["/usr/bin/open", "https://github.com/settings/keys"],
            ["/usr/bin/open", "x-apple.systempreferences:com.apple.Sharing-Settings.extension"],
        ]
