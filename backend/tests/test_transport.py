"""Offline ASGI integration: actual FastAPI routes, SQLite and MockLLM graph."""
import asyncio
import json
import logging
from pathlib import Path
import os
import time
from uuid import uuid4

import pytest
import anyio
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.transport import QueryRedactor, safe_file, Transport, Peer
from app.config import MockLLM, ModelRouter, ProviderUnavailable
from app.main import create_app
from app.protocol import ServerEvent

TOKEN = "offline-test-session-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WS = f"/ws/agent?token={TOKEN}"


def route(name, task="", answer=""):
    if name != "finish" and not task:
        task = "Plan a local task"
    return json.dumps({"route": name, "task": task, "answer": answer or ("Test completed" if name == "finish" else "")})


def app(tmp_path, router=None, *, token=TOKEN):
    return create_app(router=router or ModelRouter(local=MockLLM(route("finish"))),
                      workspace_root=tmp_path / "workspace",
                      checkpoint_path=tmp_path / "workspace" / "core.sqlite",
                      session_token=token)


def run(thread, *, mode="local_only", attachments=None):
    return {"action": "run", "thread_id": thread, "prompt": "Please help", "mode": mode,
            "active_skills": [], "attachments": attachments or []}


def receive_to(socket, expected, thread):
    events = []
    for _ in range(32):
        event = socket.receive_json()
        ServerEvent.model_validate(event)
        assert event["thread_id"] == thread
        if events:
            assert event["seq_id"] > events[-1]["seq_id"]
        events.append(event)
        if event["event_type"] == expected:
            return events
    pytest.fail(f"Missing event type {expected}")


def pending_router():
    gemini = MockLLM([route("coder")])
    local = MockLLM([ProviderUnavailable("internal"), ProviderUnavailable("internal")])
    escalation = MockLLM("General diagnostic")
    return ModelRouter(local=local, gemini=gemini, escalation=escalation), escalation


def test_rest_auth_origin_state_metadata_and_range(tmp_path):
    with TestClient(app(tmp_path)) as client:
        thread = str(uuid4())
        assert client.get("/api/skills").status_code == 401
        assert client.get("/api/skills", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/api/skills", headers=AUTH | {"Origin": "https://evil.example"}).status_code == 403
        assert client.get(f"/api/skills?token={TOKEN}").status_code == 401
        assert "media" in [row["id"] for row in client.get("/api/skills", headers=AUTH | {"Origin": "http://localhost:1420"}).json()]
        assert client.get(f"/api/threads/{thread}/state", headers=AUTH).status_code == 404
        assert client.get("/api/threads/wrong/state", headers=AUTH).status_code == 400
        assert client.get("/health").json()["runtime_ready"]
        root = tmp_path / "workspace"
        file = root / "documents" / "asset.bin"
        file.write_bytes(b"0123456789")
        params = {"path": "documents/asset.bin", "token": TOKEN}
        assert client.get("/api/files", params={"path": "documents/asset.bin"}, headers=AUTH).status_code == 401
        full = client.get("/api/files", params=params)
        assert full.status_code == 200 and full.content == b"0123456789"
        ranged = client.get("/api/files", params=params, headers={"Range": "bytes=2-5"})
        assert ranged.status_code == 206 and ranged.content == b"2345"
        assert ranged.headers["content-range"] == "bytes 2-5/10"
        assert ranged.headers["cache-control"] == "no-store"
        assert client.get("/api/files", params=params, headers={"Range": "bytes=99-100"}).status_code == 416
        assert client.get("/api/files", params=[("path", "documents/asset.bin"), ("token", TOKEN),
                                                  ("token", TOKEN)]).status_code == 401


@pytest.mark.parametrize("path", ["../outside.txt", "documents/../../outside.txt", "documents\\foo",
    "documents/C:/foo", "core.sqlite", "documents/.env", "documents/secret.key",
    "documents/copy.sqlite", "projects/.git/config", "documents", "/etc/passwd"])
def test_file_path_security(tmp_path, path):
    with TestClient(app(tmp_path)) as client:
        root = tmp_path / "workspace"
        (tmp_path / "outside.txt").write_text("private")
        for name in [".env", "secret.key", "copy.sqlite"]:
            (root / "documents" / name).write_text("private")
        (root / "projects" / ".git").mkdir()
        (root / "projects" / ".git" / "config").write_text("private")
        response = client.get("/api/files", params={"path": path, "token": TOKEN})
        assert response.status_code == 404 and b"private" not in response.content


def test_file_hardlink_or_symlink_cannot_alias_secret(tmp_path):
    with TestClient(app(tmp_path)) as client:
        root = tmp_path / "workspace"
        (tmp_path / "outside.txt").write_text("private")
        # Hardlink is available on CI filesystems without admin privileges.
        os.link(tmp_path / "outside.txt", root / "documents" / "hard.txt")
        assert client.get("/api/files", params={"path": "documents/hard.txt", "token": TOKEN}).status_code == 404
        try:
            (root / "documents" / "link.txt").symlink_to(tmp_path / "outside.txt")
        except (OSError, NotImplementedError):
            return  # Windows may disable unprivileged symlink creation.
        assert client.get("/api/files", params={"path": "documents/link.txt", "token": TOKEN}).status_code == 404


@pytest.mark.parametrize("url,headers", [
    ("/ws/agent", {}), ("/ws/agent?token=wrong", {}),
    (WS + "&token=" + TOKEN, {}), (WS, {"Origin": "https://evil.example"}),
])
def test_websocket_requires_token_and_allowed_origin(tmp_path, url, headers):
    with TestClient(app(tmp_path)) as client, pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(url, headers=headers):
            pass


def test_missing_server_token_fails_closed_even_dev_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("DEV_MODE", "true")
    monkeypatch.delenv("SESSION_TOKEN", raising=False)
    with TestClient(app(tmp_path, token=None)) as client:
        assert not client.get("/health").json()["runtime_ready"]
        assert client.get("/api/skills", headers=AUTH).status_code == 401
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(WS):
            pass


def test_websocket_run_state_and_durable_sequence(tmp_path):
    thread = str(uuid4())
    with TestClient(app(tmp_path)) as client:
        with client.websocket_connect(WS) as socket:
            socket.send_json(run(thread))
            first = receive_to(socket, "done", thread)
            assert first[0]["event_type"] == "node_start"
            assert any(e["event_type"] == "token_stream" and e["payload"]["text"] == "Test completed" for e in first)
        state = client.get(f"/api/threads/{thread}/state", headers=AUTH).json()
        assert state["status"] == "completed" and state["messages"][-1]["role"] == "assistant"
        assert state["seq_id"] >= first[-1]["seq_id"]
    with TestClient(app(tmp_path)) as client:
        before = client.get(f"/api/threads/{thread}/state", headers=AUTH).json()
        assert before["seq_id"] == state["seq_id"]
        with client.websocket_connect(WS) as socket:
            socket.send_json(run(thread))
            again = receive_to(socket, "done", thread)
            assert again[0]["seq_id"] > before["seq_id"]


def test_websocket_reconnect_pending_requires_displayed_exact_action(tmp_path):
    thread = str(uuid4())
    router, escalation = pending_router()
    with TestClient(app(tmp_path, router)) as client:
        with client.websocket_connect(WS) as socket:
            socket.send_json({"action": "hitl_response", "thread_id": thread, "decision": "approve"})
            assert receive_to(socket, "error", thread)
            socket.send_json(run(thread, mode="hybrid"))
            events = receive_to(socket, "hitl_required", thread)
            pending_action = events[-1]["payload"]["pending_action"]
            assert not escalation.calls
        state = client.get(f"/api/threads/{thread}/state", headers=AUTH).json()
        assert state["pending_action"] == pending_action
    # Process restart; state restore registers the checkpoint for the new WS.
    with TestClient(app(tmp_path, router)) as client:
        state = client.get(f"/api/threads/{thread}/state", headers=AUTH).json()
        assert state["status"] == "awaiting_approval"
        with client.websocket_connect(WS) as socket:
            restored = receive_to(socket, "hitl_required", thread)
            assert restored[-1]["payload"]["pending_action"] == pending_action
            assert restored[-1]["seq_id"] > events[-1]["seq_id"]
            socket.send_json({"action": "hitl_response", "thread_id": thread, "decision": "approve"})
            assert receive_to(socket, "done", thread)
            socket.send_json({"action": "hitl_response", "thread_id": thread, "decision": "approve"})
            assert receive_to(socket, "error", thread)
        assert len(escalation.calls) == 1


def test_cancel_pending_and_no_approval_side_effect(tmp_path):
    thread = str(uuid4())
    router, escalation = pending_router()
    with TestClient(app(tmp_path, router)) as client, client.websocket_connect(WS) as socket:
        socket.send_json(run(thread, mode="hybrid"))
        receive_to(socket, "hitl_required", thread)
        socket.send_json({"action": "cancel", "thread_id": thread})
        assert receive_to(socket, "cancelled", thread)
        assert client.get(f"/api/threads/{thread}/state", headers=AUTH).json()["status"] == "cancelled"
        socket.send_json({"action": "hitl_response", "thread_id": thread, "decision": "approve"})
        receive_to(socket, "error", thread)
        assert not escalation.calls


class SlowMock(MockLLM):
    async def complete(self, messages):
        await asyncio.sleep(60)
        return await super().complete(messages)


def test_cancel_running_without_waiting_for_provider(tmp_path):
    thread = str(uuid4())
    router = ModelRouter(local=SlowMock(route("finish")))
    with TestClient(app(tmp_path, router)) as client, client.websocket_connect(WS) as socket:
        socket.send_json(run(thread))
        receive_to(socket, "node_start", thread)
        for _ in range(100):
            state = client.get(f"/api/threads/{thread}/state", headers=AUTH)
            if state.status_code == 200 and state.json().get("status") == "running":
                break
            time.sleep(0.01)
        else:
            pytest.fail("Graph did not start")
        socket.send_json({"action": "cancel", "thread_id": thread})
        receive_to(socket, "cancelled", thread)
        assert client.get(f"/api/threads/{thread}/state", headers=AUTH).json()["status"] == "cancelled"


def test_malformed_messages_and_attachment_rejection(tmp_path):
    thread = str(uuid4())
    with TestClient(app(tmp_path)) as client, client.websocket_connect(WS) as socket:
        socket.send_json(run(thread) | {"new_field": "not allowed"})
        receive_to(socket, "error", thread)
        socket.send_json(run(thread, attachments=["../private.txt"]))
        receive_to(socket, "error", thread)
        socket.send_json(run(thread))
        receive_to(socket, "done", thread)


def test_websocket_binary_rejected(tmp_path):
    with TestClient(app(tmp_path)) as client, client.websocket_connect(WS) as socket:
        socket.send_bytes(b"not JSON")
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


def test_query_tokens_redacted_before_uvicorn_logging():
    redactor = QueryRedactor()
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "%s",
                               ("/api/files?path=a&%74oken=MYSECRET",), None)
    assert redactor.filter(record)
    assert "MYSECRET" not in record.getMessage()
    record = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, 'WebSocket "/ws/agent?token=MYSECRET" accepted', (), None)
    assert redactor.filter(record) and "MYSECRET" not in record.getMessage()


def test_new_pending_action_requires_new_socket_even_on_same_thread(tmp_path):
    thread = str(uuid4())
    local = MockLLM([ProviderUnavailable("failed") for _ in range(4)])
    gemini = MockLLM([route("coder"), route("coder")])
    escalation = MockLLM("Diagnostic")
    router = ModelRouter(local=local, gemini=gemini, escalation=escalation)
    with TestClient(app(tmp_path, router)) as client:
        with client.websocket_connect(WS) as socket:
            socket.send_json(run(thread, mode="hybrid"))
            first = receive_to(socket, "hitl_required", thread)[-1]["payload"]["pending_action"]
            socket.send_json({"action": "hitl_response", "thread_id": thread, "decision": "reject"})
            receive_to(socket, "done", thread)
            socket.send_json(run(thread, mode="hybrid"))
            with pytest.raises(WebSocketDisconnect):
                for _ in range(32):
                    event = socket.receive_json()
                    assert event["event_type"] != "hitl_required"
        state = client.get(f"/api/threads/{thread}/state", headers=AUTH).json()
        assert state["status"] == "awaiting_approval"
        assert state["pending_action"]["action_id"] != first["action_id"]
        assert not escalation.calls
        with client.websocket_connect(WS) as socket:
            receive_to(socket, "hitl_required", thread)
            socket.send_json({"action": "hitl_response", "thread_id": thread, "decision": "approve"})
            receive_to(socket, "done", thread)
        assert len(escalation.calls) == 1


@pytest.mark.asyncio
async def test_socket_scope_cancel_during_disconnect_joins_peer_tasks(monkeypatch, tmp_path):
    """Reproduce ASGI cancellation during disconnect; no leaked socket task.

    Starlette's TestClient sends a disconnect and then cancels the surrounding
    AnyIO scope. The two can be scheduled in either order on any OS.
    """
    import aiosqlite

    writer_started = asyncio.Event()
    writer_finished = asyncio.Event()
    receive_started = asyncio.Event()

    async def observed_writer(peer):
        writer_started.set()
        try:
            await asyncio.sleep(60)
        finally:
            writer_finished.set()

    monkeypatch.setattr(Peer, "writer", observed_writer)

    class FakeSocket:
        async def accept(self):
            pass

        async def receive(self):
            receive_started.set()
            await writer_started.wait()
            # Deliver disconnect, then cancel the enclosing scope on the
            # next loop turn while socket reader/writer are being joined.
            asyncio.get_running_loop().call_soon(request_scope.cancel)
            return {"type": "websocket.disconnect", "code": 1000}

    async with aiosqlite.connect(tmp_path / "seq.sqlite") as connection:
        hub = Transport(None, connection, tmp_path, tmp_path / "seq.sqlite")
        with anyio.CancelScope() as request_scope:
            await hub.socket(FakeSocket())
        assert receive_started.is_set()
        assert writer_finished.is_set()
        assert not hub.peers
