"""Offline contract, storage, authentication and safe provider lifetime tests."""
from __future__ import annotations

import asyncio
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from app.api import model_settings as api
from app.main import create_app
from app.settings.models import ModelSettingsManager
from app.settings.vault import UnavailableVault, VaultUnavailable

_TOKEN = "p" * 64
_AUTH = {"Authorization": "Bearer " + _TOKEN}
_FORM = {
    "local_base_url": "http://localhost:11434/v1",
    "local_model": "qwen:latest",
    "gemini_model": "gemini-2.5-flash",
    "gemini_escalation_model": "gemini-2.5-pro",
}


class MemoryVault:
    def __init__(self, record=None):
        self.record = record
        self.writes = 0
        self.fail_write = False
        self.fail_read = False

    def read(self):
        if self.fail_read:
            raise VaultUnavailable("vault")
        return self.record

    def write(self, record):
        if self.fail_write:
            raise VaultUnavailable("vault")
        self.writes += 1
        self.record = record


@pytest.fixture(autouse=True)
def no_model_environment(monkeypatch):
    for name in ("LOCAL_LLM_BASE_URL", "LOCAL_LLM_MODEL", "LOCAL_LLM_API_KEY",
                 "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_ESCALATION_MODEL",
                 "LOCAL_LLM_FALLBACK_MODEL"):
        monkeypatch.delenv(name, raising=False)


def desktop(tmp_path, vault):
    return create_app(workspace_root=tmp_path / "workspace", ssh_setup_root=tmp_path / "ssh",
                      model_settings=ModelSettingsManager(vault), session_token=_TOKEN)


def status(client):
    response = client.get("/api/models/settings", headers=_AUTH)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_desktop_only_and_auth(tmp_path):
    vault = MemoryVault()
    with TestClient(create_app(workspace_root=tmp_path / "dev", session_token=_TOKEN)) as client:
        assert client.get("/api/models/settings", headers=_AUTH).status_code == 404
        assert client.post("/api/models/detect", json={}, headers=_AUTH).status_code in (404, 405)
    with TestClient(desktop(tmp_path, vault)) as client:
        assert client.get("/api/models/settings").status_code == 401
        assert client.post("/api/models/settings", json=_FORM).status_code == 401
        assert client.post("/api/models/settings", json=_FORM,
                           headers=_AUTH | {"Origin": "https://example.org"}).status_code == 403
        assert client.post("/api/models/detect", json={}).status_code == 401
    assert vault.writes == 0


def test_store_only_in_vault_and_restart(tmp_path):
    vault = MemoryVault()
    path = tmp_path / "workspace"
    old_data = path / "projects" / "old.txt"
    old_data.parent.mkdir(parents=True)
    old_data.write_text("preserved")
    local_key = "fake-local-token"
    gemini_key = "fake-gemini-token"

    app = desktop(tmp_path, vault)
    with TestClient(app) as client:
        assert status(client)["settings"]["local_base_url"] is None
        assert not client.get("/health").json()["gemini_configured"]
        response = client.post("/api/models/settings", json=_FORM | {
            "local_api_key": local_key, "gemini_api_key": gemini_key,
        }, headers=_AUTH)
        assert response.status_code == 200
        assert local_key not in response.text and gemini_key not in response.text
        assert response.json()["restart_required"]
        assert response.json()["settings"]["local_base_url"] == "http://127.0.0.1:11434/v1"
        assert response.json()["settings"]["local_api_key_configured"]
        assert response.json()["settings"]["gemini_api_key_configured"]
        assert not client.get("/health").json()["gemini_configured"]
        assert app.state.model_router.gemini is None and app.state.model_router.local is None

    assert vault.writes == 1
    assert json.loads(vault.record)["settings"]["local_api_key"] == local_key
    app2 = desktop(tmp_path, vault)
    with TestClient(app2) as client:
        assert not status(client)["restart_required"]
        assert client.get("/health").json()["gemini_configured"]
        assert app2.state.model_router.gemini is not None
        assert app2.state.model_router.local.endpoint == "http://127.0.0.1:11434/v1"
        assert app2.state.model_router.local._key == local_key
        assert old_data.read_text() == "preserved"
    db = sqlite3.connect(path / "axon.sqlite")
    try:
        rows = db.execute("select thread_id,event,outcome from axon_audit").fetchall()
        assert ("model-settings", "model_settings_save", "completed") in rows
    finally:
        db.close()
    for file in tmp_path.rglob("*"):
        if file.is_file():
            assert local_key.encode() not in file.read_bytes()
            assert gemini_key.encode() not in file.read_bytes()


def test_keep_clear_and_endpoint_binding(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "qwen:latest")
    monkeypatch.setenv("LOCAL_LLM_API_KEY", "trusted-original-key")
    monkeypatch.setenv("GEMINI_API_KEY", "existing-env-key")
    vault = MemoryVault()
    with TestClient(desktop(tmp_path, vault)) as client:
        assert status(client)["settings"]["local_api_key_configured"]
        same = client.post("/api/models/settings", json=_FORM, headers=_AUTH)
        assert same.status_code == 200
        assert same.json()["settings"]["local_api_key_configured"]
        # Not implicitly copied to persistent storage.
        assert "local_api_key" not in json.loads(vault.record)["settings"]
        assert "gemini_api_key" not in json.loads(vault.record)["settings"]
        moved = _FORM | {"local_base_url": "http://192.168.1.5:8080/v1"}
        saved = client.post("/api/models/settings", json=moved, headers=_AUTH)
        assert saved.status_code == 200
        assert not saved.json()["settings"]["local_api_key_configured"]
        assert saved.json()["settings"]["gemini_api_key_configured"]
        saved = client.post("/api/models/settings", json=moved | {
            "local_api_key": "dedicated-new-key", "gemini_api_key": None,
        }, headers=_AUTH)
        assert saved.status_code == 200
        assert saved.json()["settings"]["local_api_key_configured"]
        assert not saved.json()["settings"]["gemini_api_key_configured"]
        repeated = client.post("/api/models/settings", json=moved, headers=_AUTH)
        assert repeated.status_code == 200
        assert repeated.json()["settings"]["local_api_key_configured"]
        assert not repeated.json()["settings"]["gemini_api_key_configured"]
    app = desktop(tmp_path, vault)
    with TestClient(app) as client:
        assert not client.get("/health").json()["gemini_configured"]
        assert app.state.model_router.local._key == "dedicated-new-key"
    # Changing env host later must not forward a new environment credential
    # to a saved, different local endpoint when no GUI key was supplied.
    no_key_record = MemoryVault(json.dumps({"version":1, "settings":_FORM}).encode())
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://localhost:8080/v1")
    with TestClient(desktop(tmp_path, no_key_record)) as client:
        assert not status(client)["settings"]["local_api_key_configured"]


@pytest.mark.parametrize("invalid", [
    {"local_base_url": "https://example.com/v1"},
    {"local_base_url": "http://user:secret@127.0.0.1"},
    {"local_base_url": "http://127.0.0.1/?secret=present"},
    {"local_base_url": "http://169.254.169.254"},
    {"local_base_url": "http://lan.local"},
    {"local_model": None}, {"gemini_api_key": "bad secret"},
    {"gemini_api_key": "too-long" * 400},
    {"gemini_model": "sensitive-marker", "gemini_api_key": "sensitive-marker"},
    {"unknown": "private-marker"},
])
def test_invalid_settings_do_not_echo_or_write(tmp_path, invalid):
    vault = MemoryVault()
    with TestClient(desktop(tmp_path, vault)) as client:
        response = client.post("/api/models/settings", json=_FORM | invalid, headers=_AUTH)
        assert response.status_code in (400, 413)
        for marker in ("sensitive-marker", "bad secret", "private-marker", "secret=present"):
            assert marker not in response.text
        assert vault.writes == 0


def test_duplicate_malformed_and_non_json(tmp_path):
    vault = MemoryVault()
    with TestClient(desktop(tmp_path, vault)) as client:
        for value in (b"not json", b'{"local_api_key":"sensitive-marker","local_api_key":null}'):
            response = client.post("/api/models/settings", content=value,
                                   headers=_AUTH | {"Content-Type":"application/json"})
            assert response.status_code == 400
            assert "sensitive-marker" not in response.text
        assert client.post("/api/models/settings", content=b"secret", headers=_AUTH).status_code == 415
        assert client.post("/api/models/settings", content=b" " * 4097,
                           headers=_AUTH | {"Content-Type":"application/json"}).status_code == 413
        assert vault.writes == 0


@pytest.mark.parametrize("vault", [UnavailableVault(), MemoryVault(b'{"version":9}'),
    MemoryVault(json.dumps({"version":1, "settings":_FORM | {
        "gemini_api_key":"secret-key", "gemini_model":"secret-key"}}).encode())])
def test_unavailable_or_corrupt_vault_fails_closed(tmp_path, vault):
    with TestClient(desktop(tmp_path, vault)) as client:
        assert not status(client)["storage_available"]
        response = client.post("/api/models/settings", json=_FORM | {"gemini_api_key":"secret-key"}, headers=_AUTH)
        assert response.status_code == 503
        assert "secret-key" not in response.text


def test_failed_write_preserves_previous_and_no_restart(tmp_path):
    vault = MemoryVault()
    vault.fail_write = True
    with TestClient(desktop(tmp_path, vault)) as client:
        before = status(client)
        response = client.post("/api/models/settings", json=_FORM, headers=_AUTH)
        assert response.status_code == 503
        after = status(client)
        assert not after["storage_available"]
        assert before["settings"] == after["settings"]
        assert not after["restart_required"] and vault.record is None


def test_discovery_only_explicit_fixed_ports(tmp_path, monkeypatch):
    probes = []

    class Writer:
        def close(self):
            pass
        async def wait_closed(self):
            pass

    async def fake_open(host, port):
        probes.append((host, port))
        if port == 8080:
            raise OSError("not reachable")
        return object(), Writer()

    monkeypatch.setattr(asyncio, "open_connection", fake_open)
    vault = MemoryVault()
    with TestClient(desktop(tmp_path, vault)) as client:
        assert status(client)["storage_available"]
        assert probes == []
        invalid = client.post("/api/models/detect", json={"host": "attacker"}, headers=_AUTH)
        assert invalid.status_code == 400 and probes == []
        detected = client.post("/api/models/detect", json={}, headers=_AUTH)
        assert detected.status_code == 200
        services = detected.json()["services"]
        assert [s["reachable"] for s in services] == [True, True, False]
        assert sorted(probes) == [("127.0.0.1", p) for p in (1234, 8080, 11434)]
        assert all(s["base_url"].startswith("http://127.0.0.1:") for s in services)
        assert vault.writes == 0
