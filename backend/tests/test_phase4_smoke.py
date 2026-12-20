"""Offline live HTTP + WebSocket gate, independent of Chromium availability."""
import json
from uuid import uuid4

import httpx
from websockets.sync.client import connect

from app.models.router import MockLLM, ModelRouter
from app.protocol import ServerEvent
from e2e.harness import ORIGIN, live_backend, route, write_proposal


def run(thread, prompt, mode="local_only"):
    return {"action": "run", "thread_id": thread, "prompt": prompt, "mode": mode,
            "active_skills": [], "attachments": []}


def event_until(ws, thread, expected):
    seq = -1
    for _ in range(32):
        event = json.loads(ws.recv(timeout=10))
        ServerEvent.model_validate(event)
        assert event["thread_id"] == thread and event["seq_id"] > seq
        seq = event["seq_id"]
        if event["event_type"] == expected:
            return event
    raise AssertionError(f"Missing {expected} event")


def test_live_loopback_modes_restore_coder_write_and_file_download(tmp_path):
    path = "projects/demo/approved.txt"
    content = "Approved by loopback test"
    local = MockLLM([route(answer="First thread"), route("coder"), write_proposal(path, content),
                     "Hybrid local plan"])
    gemini = MockLLM([route(answer="Gemini thread"), route("coder"), route(answer="Hybrid thread")])
    with live_backend(tmp_path, ModelRouter(local=local, gemini=gemini)) as backend:
        headers = {"Authorization": f"Bearer {backend.token}", "Origin": ORIGIN}
        ws_url = backend.base.replace("http:", "ws:") + f"/ws/agent?token={backend.token}"
        first, second, third, fourth = (str(uuid4()) for _ in range(4))
        with httpx.Client(base_url=backend.base, headers=headers, trust_env=False) as client:
            assert client.get("/health").json()["runtime_ready"]
            assert client.get("/api/skills", headers={"Authorization": "Bearer wrong"}).status_code == 401
            assert next(row for row in client.get("/api/skills").json() if row["id"]=="media")["dependencies_ready"] is False
            with connect(ws_url, origin=ORIGIN, proxy=None) as ws:
                ws.send(json.dumps(run(first, "local test")))
                event_until(ws, first, "done")
                assert len(local.calls) == 1 and not gemini.calls
                ws.send(json.dumps(run(second, "Please write")))
                pending = event_until(ws, second, "hitl_required")["payload"]["pending_action"]
                assert not (backend.workspace / path).exists()
            state = client.get(f"/api/threads/{second}/state").json()
            assert state["pending_action"] == pending
            with connect(ws_url, origin=ORIGIN, proxy=None) as ws:
                restored = event_until(ws, second, "hitl_required")["payload"]["pending_action"]
                assert restored == pending
                ws.send(json.dumps({"action": "hitl_response", "thread_id": second, "decision": "approve"}))
                event_until(ws, second, "done")
                assert (backend.workspace / path).read_text(encoding="utf-8") == content
                assert client.get("/api/files", params={"path": path, "token": backend.token}).content == content.encode()
                ws.send(json.dumps(run(third, "Gemini test", "gemini_only")))
                event_until(ws, third, "done")
                ws.send(json.dumps(run(fourth, "Hybrid test", "hybrid")))
                event_until(ws, fourth, "done")
            assert len(local.calls) == 4 and len(gemini.calls) == 3
            assert client.get(f"/api/threads/{first}/state").json()["messages"][-1]["content"] == "First thread"
            assert client.get(f"/api/threads/{third}/state").json()["messages"][-1]["content"] == "Gemini thread"
            assert client.get(f"/api/threads/{fourth}/state").json()["messages"][-1]["content"] == "Hybrid thread"
