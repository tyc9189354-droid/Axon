"""Real graph + SQLite + actual local tools, no external model/download."""
import json
from uuid import uuid4

import pytest

from app.agents.graph import GraphServiceError
from app.config import MockLLM, ModelRouter
from app.main import create_app


def application(tmp_path, model, cloud=None):
    return create_app(
        router=ModelRouter(local=model, gemini=cloud),
        checkpoint_path=tmp_path / "core.sqlite",
        workspace_root=tmp_path / "workspace",
    )


def coder_route():
    return json.dumps({"route": "coder", "task": "Propose a test file", "answer": ""})


@pytest.mark.asyncio
async def test_real_reader_hybrid_no_cloud_egress(tmp_path, monkeypatch):
    from app.agents.reader import ReaderService
    from app.tools.doc_tools import DocumentError

    async def no_cached_vectors(*args, **kwargs):
        raise DocumentError("offline test has no embedding model")

    monkeypatch.setattr(ReaderService, "_retrieve", no_cached_vectors)
    local, cloud = MockLLM("Local summary only"), MockLLM("MUST NOT CALL")
    app = application(tmp_path, local, cloud)
    async with app.router.lifespan_context(app):
        root = tmp_path / "workspace"
        (root / "documents").mkdir(exist_ok=True)
        (root / "documents/in.txt").write_text("PRIVATE_READER_INPUT local indexing", encoding="utf-8")
        service = app.state.graph_service
        thread = str(uuid4())
        events = []

        async def callback(kind, payload):
            events.append((kind, payload))

        state = await service.start(thread, "Read this document", mode="hybrid",
                                    attachments=["documents/in.txt"], event_callback=callback)
        assert state["status"] == "completed"
        assert state["artifacts"]
        brief = root / state["artifacts"][0]["rel_path"]
        assert brief.is_file() and "PRIVATE_READER_INPUT" in brief.read_text(encoding="utf-8")
        assert not cloud.calls
        assert "PRIVATE_READER_INPUT" not in repr(state)
        assert any(kind == "node_start" and payload["agent"] == "reader" for kind, payload in events)
        with pytest.raises((GraphServiceError, ValueError)):
            await service.start(str(uuid4()), "read", mode="local_only", attachments=["../core.sqlite"])


@pytest.mark.asyncio
async def test_real_coder_approval_restart_and_replay(tmp_path):
    root = tmp_path / "workspace"
    path = root / "projects/demo/result.txt"
    path.parent.mkdir(parents=True)
    proposal = json.dumps({"op": "write", "path": "projects/demo/result.txt", "content": "測試內容"})
    thread = str(uuid4())
    app = application(tmp_path, MockLLM([coder_route(), proposal]))
    async with app.router.lifespan_context(app):
        service = app.state.graph_service
        pending = await service.start(thread, "Write a file", mode="local_only")
        assert pending["status"] == "awaiting_approval"
        assert not path.exists()
        action_id = pending["pending_action"]["action_id"]
    app = application(tmp_path, MockLLM("not used"))
    async with app.router.lifespan_context(app):
        service = app.state.graph_service
        done = await service.resume(thread, action_id, approve=True)
        assert done["status"] == "completed", done
        assert path.read_text(encoding="utf-8") == "測試內容"
        assert done["artifacts"][0]["rel_path"] == "projects/demo/result.txt"
        with pytest.raises(GraphServiceError):
            await service.resume(thread, action_id, approve=True)
        assert any(event["event"] == "coder_write" and event["outcome"] == "completed"
                   for event in await service.audit_events(thread))


@pytest.mark.asyncio
async def test_coder_reject_or_changed_target_never_overwrites(tmp_path):
    root = tmp_path / "workspace"
    path = root / "projects/demo/result.txt"
    path.parent.mkdir(parents=True)
    path.write_text("original", encoding="utf-8")
    proposal = json.dumps({"op": "write", "path": "projects/demo/result.txt", "content": "new"})
    app = application(tmp_path, MockLLM([coder_route(), proposal, coder_route(), proposal]))
    async with app.router.lifespan_context(app):
        service = app.state.graph_service
        t1, t2 = str(uuid4()), str(uuid4())
        pending = await service.start(t1, "Write", mode="local_only")
        rejected = await service.resume(t1, pending["pending_action"]["action_id"], approve=False)
        assert rejected["status"] == "rejected" and path.read_text() == "original"
        pending = await service.start(t2, "Write", mode="local_only")
        path.write_text("changed on disk", encoding="utf-8")
        result = await service.resume(t2, pending["pending_action"]["action_id"], approve=True)
        assert result["status"] == "failed"
        assert path.read_text() == "changed on disk"
