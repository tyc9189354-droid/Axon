from contextlib import asynccontextmanager
import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.agents.graph import ESCALATION_DIAGNOSTIC, GraphServiceError
from app.config import MockLLM, ModelRouter, ProviderUnavailable
from app.main import create_app
from app.skills.registry import SkillRegistry, SkillRegistryError


def route(name, task="Plan an action", answer=""):
    if name == "finish":
        task = ""
        answer = answer or "Done planning."
    return json.dumps({"route": name, "task": task, "answer": answer})


@asynccontextmanager
async def core(tmp_path, router, registry=None):
    application = create_app(
        router=router, registry=registry, checkpoint_path=tmp_path / "core.sqlite",
        workspace_root=tmp_path / "workspace",
    )
    async with application.router.lifespan_context(application):
        assert application.state.core_graph_ready
        yield application.state.graph_service
    assert not application.state.core_graph_ready


@pytest.mark.asyncio
async def test_local_reader_coder_finish_and_no_skill(tmp_path):
    local = MockLLM([route("reader"), "read plan", route("coder"), "code plan", route("finish")])
    gemini = MockLLM("unused")
    async with core(tmp_path, ModelRouter(local=local, gemini=gemini)) as service:
        thread = str(uuid4())
        state = await service.start(thread, "test", mode="local_only")
        assert state["status"] == "completed"
        assert state["iteration_count"] == 5
        assert [x["route"] for x in state["observations"]] == ["reader", "coder"]
        assert not gemini.calls
        assert "skill:media" not in local.calls[0][0]["content"]
        assert await service.state(thread) == state
        assert (await service.audit_events(thread))[-1]["event"] == "supervisor"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["not json", route("skill:media"), route("shell"), '{"route":"finish","answer":"ok","command":"rm"}'])
async def test_invalid_route_fails_closed(tmp_path, bad):
    local = MockLLM([bad])
    async with core(tmp_path, ModelRouter(local=local)) as service:
        state = await service.start(str(uuid4()), "test", mode="local_only")
        assert state["status"] == "failed"
        assert len(local.calls) == 1


@pytest.mark.asyncio
async def test_active_media_not_ready(tmp_path):
    local = MockLLM(route("finish"))
    async with core(tmp_path, ModelRouter(local=local)) as service:
        with pytest.raises(SkillRegistryError):
            await service.start(str(uuid4()), "test", mode="local_only", active_skills=["media"])
        assert not local.calls


@pytest.mark.asyncio
async def test_iteration_and_retry_limits(tmp_path):
    local = MockLLM(route("reader"))
    async with core(tmp_path, ModelRouter(local=local)) as service:
        state = await service.start(str(uuid4()), "test", mode="local_only")
        assert state["status"] == "failed"
        assert state["iteration_count"] == len(local.calls) == 10
    local = MockLLM([route("coder"), ProviderUnavailable("private error"), ProviderUnavailable("private error")])
    cloud = MockLLM("unused")
    async with core(tmp_path, ModelRouter(local=local, gemini=cloud)) as service:
        state = await service.start(str(uuid4()), "secret", mode="local_only")
        assert state["status"] == "failed"
        assert state["coder_retry_count"] == 2
        assert not cloud.calls
        assert "private error" not in repr(state)


@pytest.mark.asyncio
async def test_hybrid_worker_content_not_egressed(tmp_path):
    local = MockLLM("LOCAL_SECRET_OBSERVATION")
    cloud = MockLLM([route("reader"), route("finish")])
    async with core(tmp_path, ModelRouter(local=local, gemini=cloud)) as service:
        state = await service.start(str(uuid4()), "test", mode="hybrid")
        assert state["status"] == "completed"
        assert len(local.calls) == 1 and len(cloud.calls) == 2
        assert "LOCAL_SECRET_OBSERVATION" not in repr(cloud.calls)
        assert "LOCAL_SECRET_OBSERVATION" in repr(state["observations"])


def pending_router():
    local = MockLLM([ProviderUnavailable("SECRET1"), ProviderUnavailable("SECRET2")])
    cloud = MockLLM([route("coder")])
    escalation = MockLLM("generic suggestion")
    return ModelRouter(local=local, gemini=cloud, escalation=escalation), escalation


@pytest.mark.asyncio
async def test_checkpoint_restart_approval_exact_and_one_shot(tmp_path):
    router, escalation = pending_router()
    thread, other = str(uuid4()), str(uuid4())
    async with core(tmp_path, router) as service:
        paused = await service.start(thread, "PRIVATE_PROMPT", mode="hybrid")
        assert paused["status"] == "awaiting_approval"
        action = paused["pending_action"]
        assert action["thread_id"] == thread
        assert action["diagnostic"] == ESCALATION_DIAGNOSTIC
        assert not escalation.calls
        with pytest.raises(GraphServiceError):
            await service.resume(other, action["action_id"], approve=True)
        with pytest.raises(GraphServiceError):
            await service.resume(thread, str(uuid4()), approve=True)
        with pytest.raises(GraphServiceError):
            await service.start(thread, "overlap", mode="hybrid")
    # Reopen a fresh graph and connections. Only the pending approved
    # diagnostic may reach the escalation provider.
    router, escalation = pending_router()
    async with core(tmp_path, router) as service:
        assert (await service.state(thread))["pending_action"] == action
        assert await service.state(other) == {}
        final = await service.resume(thread, action["action_id"], approve=True)
        assert final["status"] == "completed"
        assert final["pending_action"] is None
        assert escalation.calls == [[{"role": "user", "content": ESCALATION_DIAGNOSTIC}]]
        audit = await service.audit_events(thread)
        assert ("PRIVATE_PROMPT" not in repr(audit) and "SECRET" not in repr(audit))
        assert [x["outcome"] for x in audit if x["event"] == "escalation"] == ["claimed", "completed"]
        with pytest.raises(GraphServiceError):
            await service.resume(thread, action["action_id"], approve=True)
    router, escalation = pending_router()
    async with core(tmp_path, router) as service:
        assert (await service.state(thread))["status"] == "completed"
        with pytest.raises(GraphServiceError):
            await service.resume(thread, action["action_id"], approve=True)
        assert not escalation.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_reject_or_cancel_prevents_approval(tmp_path, cancel):
    router, escalation = pending_router()
    thread = str(uuid4())
    async with core(tmp_path, router) as service:
        paused = await service.start(thread, "test", mode="hybrid")
        action_id = paused["pending_action"]["action_id"]
        final = await (service.cancel(thread) if cancel else service.resume(thread, action_id, approve=False))
        assert final["status"] == ("cancelled" if cancel else "rejected")
        assert final["pending_action"] is None
        with pytest.raises(GraphServiceError):
            await service.resume(thread, action_id, approve=True)
        assert not escalation.calls


@pytest.mark.asyncio
async def test_gemini_only_routing_and_thread_isolation(tmp_path):
    local = MockLLM("unused")
    cloud = MockLLM([route("coder"), "cloud plan", route("finish"), route("finish")])
    async with core(tmp_path, ModelRouter(local=local, gemini=cloud)) as service:
        first, second = str(uuid4()), str(uuid4())
        assert (await service.start(first, "ONE", mode="gemini_only"))["status"] == "completed"
        assert (await service.start(second, "TWO", mode="gemini_only"))["status"] == "completed"
        assert not local.calls
        assert "ONE" not in repr(await service.state(second))
        assert "TWO" not in repr(await service.state(first))
        with pytest.raises(GraphServiceError):
            await service.start(first, "mode change", mode="local_only")


@pytest.mark.asyncio
async def test_wal_setup_persisted_claim_fail_closed_after_restart(tmp_path):
    router, escalation = pending_router()
    thread = str(uuid4())
    async with core(tmp_path, router) as service:
        action = (await service.start(thread, "test", mode="hybrid"))["pending_action"]
        connection = service._audit.conn
        checkpoint_connection = service._graph.checkpointer.conn
        assert connection is not checkpoint_connection
        for conn in (connection, checkpoint_connection):
            for pragma, expected in (("journal_mode", "wal"), ("busy_timeout", 5000)):
                async with conn.execute(f"PRAGMA {pragma}") as cursor:
                    assert (await cursor.fetchone())[0] == expected
        # Model a process crash after a durable claim but before effect.
        assert await service._audit.decide(action, "approve")
        assert await service._audit.claim_effect(action)
        assert not escalation.calls
    router, escalation = pending_router()
    async with core(tmp_path, router) as service:
        assert not await service._audit.claim_effect(action)
        assert not await service._audit.claim_effect({**action, "diagnostic": "modified"})
        with pytest.raises(GraphServiceError):
            await service.resume(thread, action["action_id"], approve=True)
        assert (await service.cancel(thread))["status"] == "cancelled"
        assert not escalation.calls


@pytest.mark.asyncio
async def test_cancel_during_provider_call_and_serial_thread_runs(tmp_path):
    import asyncio

    entered = asyncio.Event()
    blocked = asyncio.Event()

    class BlockingMock(MockLLM):
        async def complete(self, *args, **kwargs):
            entered.set()
            await blocked.wait()
            return await super().complete(*args, **kwargs)

    model = BlockingMock(route("finish"))
    thread = str(uuid4())
    async with core(tmp_path, ModelRouter(local=model)) as service:
        running = asyncio.create_task(service.start(thread, "one", mode="local_only"))
        await asyncio.wait_for(entered.wait(), 3)
        final = await asyncio.wait_for(service.cancel(thread), 3)
        assert final["status"] == "cancelled"
        with pytest.raises(asyncio.CancelledError):
            await running
        blocked.set()
        # Two simultaneous calls serialize on the same thread. Starting a
        # fresh, completed run preserves the ID, but does not reuse context.
        first, second = await asyncio.gather(
            service.start(thread, "two", mode="local_only"),
            service.start(thread, "three", mode="local_only"),
        )
        assert first["status"] == second["status"] == "completed"
        assert (await service.state(thread))["prompt"] == "three"
        assert "two" not in repr(model.calls[-1])
    with pytest.raises(GraphServiceError):
        await service.start(thread, "closed", mode="local_only")


@pytest.mark.asyncio
async def test_explicit_ready_skill_dispatch_only(tmp_path):
    from types import SimpleNamespace

    skill_root = tmp_path / "skills"
    skill_dir = skill_root / "sample"
    skill_dir.mkdir(parents=True)
    (skill_dir / "manifest.json").write_text(json.dumps({
        "id": "sample", "name": "Test simulation", "description": "No side effects",
        "enabled": True, "implemented": True, "required_modules": [],
    }))
    (skill_dir / "agent.py").write_text("# injected simulation only")
    (skill_dir / "SKILL.md").write_text("Safe test")
    calls = []

    async def simulate(state, prompt):
        calls.append((state["thread_id"], prompt))
        return {"messages": ["SIMULATED_SKILL_OUTPUT"]}

    def importer(name):
        assert name == "app.skills.sample.agent"
        return SimpleNamespace(run=simulate)

    registry = SkillRegistry(skill_root, importer=importer)
    cloud = MockLLM([route("skill:sample"), route("skill:sample"), route("finish")])
    async with core(tmp_path, ModelRouter(gemini=cloud), registry) as service:
        inactive, active = str(uuid4()), str(uuid4())
        rejected = await service.start(inactive, "test", mode="hybrid")
        assert rejected["status"] == "failed"
        assert not calls and "skill:sample" not in cloud.calls[0][0]["content"]
        accepted = await service.start(active, "test", mode="hybrid", active_skills=["sample"])
        assert accepted["status"] == "completed" and calls == [(active, "Safe test")]
        assert "SIMULATED_SKILL_OUTPUT" not in repr(cloud.calls)
        assert "SIMULATED_SKILL_OUTPUT" in repr(accepted["observations"])


@pytest.mark.asyncio
async def test_cloud_provider_error_sanitized_and_no_local_fallback(tmp_path):
    cloud = MockLLM([route("coder"), ProviderUnavailable("SECRET_PROVIDER_PAYLOAD")])
    local = MockLLM("unused")
    async with core(tmp_path, ModelRouter(local=local, gemini=cloud)) as service:
        thread = str(uuid4())
        final = await service.start(thread, "test", mode="gemini_only")
        assert final["status"] == "failed" and final["pending_action"] is None
        assert len(cloud.calls) == 2 and not local.calls
        assert "SECRET_PROVIDER_PAYLOAD" not in repr(final)
        assert "SECRET_PROVIDER_PAYLOAD" not in repr(await service.audit_events(thread))
