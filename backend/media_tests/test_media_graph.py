"""Media graph integration: mocked paid gateway, real graph and SQLite approval."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.agents.graph import GraphServiceError
from app.config import MockLLM, ModelRouter
from app.main import create_app
from app.skills.registry import SkillRegistry, SkillRegistryError

KIND = "media_cloud_generation"


def fake_registry(tmp_path, *, configured=True, result=None, blocking=None):
    skill = tmp_path / "skills" / "media"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "manifest.json").write_text(json.dumps({
        "id": "media", "name": "Media", "description": "Mock capability",
        "enabled": True, "implemented": True, "required_modules": [],
    }))
    (skill / "agent.py").write_text("# injected fake")
    (skill / "SKILL.md").write_text("Mock private skill prompt")
    calls = []
    imports = []
    probes = []

    async def generate(workspace_root, *, thread_id, prompt, cloud_allowed):
        calls.append((thread_id, prompt, cloud_allowed))
        if blocking:
            await blocking()
        if result is not None:
            return result
        job = str(uuid4())
        directory = workspace_root / "media_outputs" / job
        directory.mkdir(parents=True)
        (directory / "video.mp4").write_bytes(b"mock video data")
        return [{"type": "video", "rel_path": f"media_outputs/{job}/video.mp4", "description": "mock video"}]

    def probe():
        probes.append(True)
        return configured

    def forbidden_dispatch(*args):
        raise AssertionError("Generic skill dispatch must not bypass media approval")

    def importer(name):
        assert name == "app.skills.media.agent"
        imports.append(name)
        return SimpleNamespace(run=forbidden_dispatch, generate_media=generate, cloud_configured=probe)

    return SkillRegistry(tmp_path / "skills", importer=importer), calls, imports, probes


@asynccontextmanager
async def core(tmp_path, registry):
    local = MockLLM('{"route":"skill:media","task":"implicit","answer":""}')
    cloud = MockLLM("not authorized")
    app = create_app(router=ModelRouter(local=local, gemini=cloud), registry=registry,
                     checkpoint_path=tmp_path / "core.sqlite", workspace_root=tmp_path / "workspace")
    async with app.router.lifespan_context(app):
        yield app.state.graph_service, local, cloud


@pytest.mark.asyncio
async def test_media_no_implicit_activation_and_no_provider_before_approval(tmp_path):
    registry, calls, imports, probes = fake_registry(tmp_path)
    async with core(tmp_path, registry) as (service, local, cloud):
        # Plain slash text is not a wire authorization; a malicious route is
        # rejected without loading the media module or creating output.
        state = await service.start(str(uuid4()), "/media landscape", mode="local_only")
        assert state["status"] == "failed"
        assert len(local.calls) == 1 and not cloud.calls
        assert not calls and not imports and not probes
        assert not (tmp_path / "workspace" / "media_outputs").exists()
        assert "Mock private skill prompt" not in repr(local.calls)
        active = str(uuid4())
        pending = await service.start(active, "/media  SECRET prompt", mode="hybrid", active_skills=["media"])
        assert pending["status"] == "awaiting_approval"
        assert pending["pending_action"]["prompt"] == "SECRET prompt"
        assert set(pending["pending_action"]) == {"kind", "thread_id", "action_id", "prompt"}
        assert pending["pending_action"]["kind"] == KIND
        assert len(local.calls) == 1 and not cloud.calls
        assert not calls and len(imports) == 1 and len(probes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["hybrid", "gemini_only"])
async def test_media_approval_exact_durable_one_shot_across_restart(tmp_path, mode):
    registry, calls, _, _ = fake_registry(tmp_path)
    thread = str(uuid4())
    async with core(tmp_path, registry) as (service, local, cloud):
        pending = await service.start(thread, "Exact secret text", mode=mode, active_skills=["media"])
        action = pending["pending_action"]
        assert pending["status"] == "awaiting_approval" and not calls
        with pytest.raises(GraphServiceError):
            await service.resume(thread, str(uuid4()), approve=True)
        with pytest.raises(GraphServiceError):
            await service.resume(str(uuid4()), action["action_id"], approve=True)
        assert not local.calls and not cloud.calls
    async with core(tmp_path, registry) as (service, local, cloud):
        assert (await service.state(thread))["pending_action"] == action
        final = await service.resume(thread, action["action_id"], approve=True)
        assert final["status"] == "completed" and final["pending_action"] is None
        assert calls == [(thread, "Exact secret text", True)]
        assert len(final["artifacts"]) == 1
        assert not local.calls and not cloud.calls
        with pytest.raises(GraphServiceError):
            await service.resume(thread, action["action_id"], approve=True)
        assert not await service._audit.claim_effect({**action, "prompt": "changed"})
        events = await service.audit_events(thread)
        assert "Exact secret text" not in repr(events)
        assert [event["outcome"] for event in events if event["event"] == KIND] == [
            "approval_required", "claimed", "started", "completed"
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_media_reject_cancel_no_effect(tmp_path, cancel):
    registry, calls, _, _ = fake_registry(tmp_path)
    thread = str(uuid4())
    async with core(tmp_path, registry) as (service, local, cloud):
        pending = await service.start(thread, "private", mode="hybrid", active_skills=["media"])
        action = pending["pending_action"]
        if cancel:
            final = await service.cancel(thread)
        else:
            final = await service.resume(thread, action["action_id"], approve=False)
        assert final["status"] == ("cancelled" if cancel else "rejected")
        assert final["pending_action"] is None
        assert not calls and not local.calls and not cloud.calls
        with pytest.raises(GraphServiceError):
            await service.resume(thread, action["action_id"], approve=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,configured", [("local_only", True), ("hybrid", False), ("gemini_only", False)])
async def test_media_offline_generation_without_cloud(tmp_path, mode, configured):
    registry, calls, _, probes = fake_registry(tmp_path, configured=configured)
    thread = str(uuid4())
    async with core(tmp_path, registry) as (service, local, cloud):
        final = await service.start(thread, "local video", mode=mode, active_skills=["media"])
        assert final["status"] == "completed" and calls == [(thread, "local video", False)]
        assert not local.calls and not cloud.calls
        assert bool(probes) == (mode != "local_only")
        assert [event["outcome"] for event in await service.audit_events(thread)
                if event["event"] == "media_local_generation"] == ["started", "completed"]


@pytest.mark.asyncio
async def test_media_attachments_and_oversize_rejected_before_load(tmp_path):
    registry, calls, imports, probes = fake_registry(tmp_path)
    async with core(tmp_path, registry) as (service, local, cloud):
        for prompt, attachments in [
            ("test", ["documents/not-even-existing.pdf"]),
            ("/media", []), ("x" * 2001, []),
        ]:
            thread = str(uuid4())
            with pytest.raises(GraphServiceError):
                await service.start(thread, prompt, mode="hybrid", active_skills=["media"], attachments=attachments)
            assert await service.state(thread) == {}
        assert not calls and not imports and not probes and not local.calls and not cloud.calls


@pytest.mark.asyncio
async def test_media_fails_closed_after_effect_claim_and_restart(tmp_path):
    registry, calls, _, _ = fake_registry(tmp_path)
    thread = str(uuid4())
    async with core(tmp_path, registry) as (service, _, _):
        action = (await service.start(thread, "test", mode="hybrid", active_skills=["media"]))["pending_action"]
        assert await service._audit.decide(action, "approve")
        assert await service._audit.claim_effect(action)
    async with core(tmp_path, registry) as (service, _, _):
        with pytest.raises(GraphServiceError):
            await service.resume(thread, action["action_id"], approve=True)
        assert (await service.cancel(thread))["status"] == "cancelled"
        assert not calls


@pytest.mark.asyncio
@pytest.mark.parametrize("unsafe_result", [
    [{"type": "video", "rel_path": "documents/a.mp4", "description": "outside media area"}],
    [{"type": "video", "rel_path": "../private.mp4", "description": "traversal"}],
    [{"type": "image", "rel_path": "media_outputs/a/keyframe.png", "description": "no video"}],
    [{"type": "video", "rel_path": "media_outputs/a/script.html", "description": "invalid type"}],
    [{"type": "video", "rel_path": f"media_outputs/{uuid4()}/missing.mp4", "description": "missing"}],
])
async def test_unsafe_media_result_not_exposed(tmp_path, unsafe_result):
    registry, calls, _, _ = fake_registry(tmp_path, result=unsafe_result)
    async with core(tmp_path, registry) as (service, _, _):
        final = await service.start(str(uuid4()), "local video", mode="local_only", active_skills=["media"])
        assert final["status"] == "failed" and not final["artifacts"] and calls


@pytest.mark.asyncio
async def test_cancel_running_media(tmp_path):
    entered = asyncio.Event()
    exited = asyncio.Event()

    async def blocked():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            exited.set()

    registry, calls, _, _ = fake_registry(tmp_path, blocking=blocked)
    thread = str(uuid4())
    async with core(tmp_path, registry) as (service, _, _):
        running = asyncio.create_task(service.start(thread, "test", mode="local_only", active_skills=["media"]))
        await asyncio.wait_for(entered.wait(), 3)
        final = await asyncio.wait_for(service.cancel(thread), 3)
        with pytest.raises(asyncio.CancelledError):
            await running
        assert exited.is_set()
        assert final["status"] == "cancelled" and not final["artifacts"]
        assert calls == [(thread, "test", False)]


def test_packaged_opt_in_metadata_does_not_import_skill(monkeypatch):
    monkeypatch.delenv("AXON_MEDIA_ENABLED", raising=False)
    imports = []
    registry = SkillRegistry(importer=imports.append, dependency_probe=lambda name: True)
    assert not next(row for row in registry.metadata() if row["id"]=="media")["dependencies_ready"]
    with pytest.raises(SkillRegistryError):
        registry.route_options(["media"])
    assert not imports
    monkeypatch.setenv("AXON_MEDIA_ENABLED", "true")
    monkeypatch.setattr("app.skills.registry.shutil.which", lambda name: "/trusted/" + name)
    # Media implementation is provided by AX-050's media runtime worktree.
    assert next(row for row in registry.metadata() if row["id"]=="media")["dependencies_ready"]
    assert "skill:media" in registry.route_options(["media"])
    assert not imports
    monkeypatch.setattr("app.skills.registry.shutil.which", lambda name: None)
    assert not next(row for row in registry.metadata() if row["id"]=="media")["dependencies_ready"]
    assert not imports
