"""Persistent graph lifecycle, checkpoint access and exact approval resume."""
from __future__ import annotations

import asyncio
from collections import defaultdict
from pathlib import Path
from uuid import UUID

from langgraph.types import Command

from app.agents.graph_media import _media_prompt
from app.agents.graph_shared import GraphServiceError, _terminal
from app.agents.state import create_agent_state
from app.memory.audit import AuditStore, action_digest
from app.protocol import RunMode
from app.security import resolve_workspace_path
from app.skills.registry import SkillRegistry


class GraphService:
    """Trusted in-process API; transport authenticates access."""
    def __init__(self, graph, registry: SkillRegistry, audit: AuditStore, workspace_root: Path | None = None):
        self._graph = graph
        self._workspace_root = workspace_root
        self._registry = registry
        self._audit = audit
        self._locks = defaultdict(asyncio.Lock)
        self._running: dict[str, asyncio.Task] = {}
        self._closed = False

    @staticmethod
    def _thread(thread_id: str) -> str:
        try:
            canonical = str(UUID(thread_id))
        except (ValueError, TypeError, AttributeError):
            raise GraphServiceError("A valid UUID thread ID is required.") from None
        if canonical != thread_id:
            raise GraphServiceError("Use a canonical UUID thread ID.")
        return canonical

    def _config(self, thread_id):
        if self._closed:
            raise GraphServiceError("Core service is closed.")
        return {"configurable": {"thread_id": self._thread(thread_id)}, "recursion_limit": 32}

    async def _run(self, thread_id, input, event_callback=None):
        # Track only the invocation, not the caller's entire task: cancelling
        # a run must not cancel an unrelated caller's subsequent work.
        async def invoke():
            if event_callback is None:
                await self._graph.ainvoke(input, config=self._config(thread_id))
                return
            async for update in self._graph.astream(input, config=self._config(thread_id), stream_mode="updates"):
                for node, change in update.items():
                    if not isinstance(change, dict) or change.get("status") not in (None, "running"):
                        continue
                    route = change.get("route")
                    if route in ("reader", "coder", "supervisor", "coder_effect", "escalation") or (isinstance(route, str) and route.startswith("skill:")):
                        await event_callback("node_start", {"agent": route, "node": route})
                    elif route == "github_effect":
                        await event_callback("node_start", {"agent":"skill:github","node":"skill:github"})
                    elif route == "media_effect":
                        await event_callback("node_start", {"agent": "skill:media", "node": "skill:media"})
        task = asyncio.create_task(invoke())
        self._running[thread_id] = task
        try:
            await task
            return await self.state(thread_id)
        finally:
            self._running.pop(thread_id, None)

    async def state(self, thread_id: str) -> dict:
        snapshot = await self._graph.aget_state(self._config(thread_id))
        return dict(snapshot.values)

    async def start(self, thread_id: str, prompt: str, *, mode: RunMode, active_skills: list[str] | None = None, attachments: list[str] | None = None, event_callback=None) -> dict:
        self._config(thread_id)
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8000:
            raise GraphServiceError("A nonempty bounded text prompt is required.")
        if mode not in ("hybrid", "gemini_only", "local_only"):
            raise GraphServiceError("Invalid run mode.")
        sources = [] if attachments is None else attachments
        if not isinstance(sources, list) or len(sources) > 4:
            raise GraphServiceError("Too many or invalid attachments.")
        active = [] if active_skills is None else active_skills
        self._registry.route_options(active)
        if "media" in active:
            if sources:
                raise GraphServiceError("Media requires a text prompt; document attachments are not accepted.")
            # Validate before checkpointing or model/provider access. A slash
            # command is translated by the UI into explicit active_skills.
            _media_prompt(prompt)
        if sources and self._workspace_root is None:
            raise GraphServiceError("Attachment storage unavailable.")
        for source in sources:
            if not isinstance(source, str) or len(source) > 512 or not source.startswith("documents/") or any(part.startswith(".") or not part for part in source.split("/")):
                raise GraphServiceError("Only explicit document paths are accepted.")
            path = resolve_workspace_path(self._workspace_root, source, require_exists=True)
            if not path.is_file() or not path.is_relative_to(self._workspace_root / "documents") or path.suffix.lower() not in {".pdf", ".html", ".htm", ".txt", ".md"}:
                raise GraphServiceError("Attachment is not a supported document.")
        async with self._locks[thread_id]:
            previous = await self.state(thread_id)
            if previous and previous.get("status") in ("running", "awaiting_approval"):
                raise GraphServiceError("Thread has an unfinished run.")
            if previous and previous.get("mode") != mode:
                raise GraphServiceError("Create a new thread to change provider mode.")
            initial = create_agent_state(thread_id, active_skills=list(active))
            initial.update({
                "mode": mode, "prompt": prompt, "status": "running", "route": "supervisor", "attachments": list(sources),
                "current_task": "", "observations": [], "final_answer": "",
                "messages": [{"role": "user", "content": prompt}],
            })
            return await self._run(thread_id, initial, event_callback)

    async def _pending_decision(self, thread_id: str, action_id: str, decision: str, event_callback=None) -> dict:
        current = await self.state(thread_id)
        action = current.get("pending_action")
        if (
            current.get("status") != "awaiting_approval" or not action
            or action.get("action_id") != action_id or action.get("thread_id") != thread_id
        ):
            raise GraphServiceError("No matching pending action for this thread.")
        if not await self._audit.decide(action, decision):
            raise GraphServiceError("Pending action already decided; refuses replay.")
        return await self._run(thread_id, Command(resume={
            "thread_id": thread_id, "action_id": action_id,
            "digest": action_digest(action), "decision": decision,
        }), event_callback)

    async def resume(self, thread_id: str, action_id: str, *, approve: bool, event_callback=None) -> dict:
        self._config(thread_id)
        if type(approve) is not bool:
            raise GraphServiceError("Approval must be a boolean.")
        async with self._locks[thread_id]:
            return await self._pending_decision(thread_id, action_id, "approve" if approve else "reject", event_callback)

    async def cancel(self, thread_id: str) -> dict:
        self._config(thread_id)
        running = self._running.get(thread_id)
        if running is not None and running is not asyncio.current_task():
            running.cancel()
            # The model transport is cancellable; no side effect can be retried.
            await asyncio.gather(running, return_exceptions=True)
        async with self._locks[thread_id]:
            current = await self.state(thread_id)
            if current.get("status") == "awaiting_approval":
                action = current["pending_action"]
                # A crashed resume may already have consumed the approval. In
                # that case the approval cannot replay; terminate the checkpoint.
                if await self._audit.decide(action, "cancel"):
                    return await self._run(thread_id, Command(resume={
                        "thread_id": thread_id, "action_id": action["action_id"],
                        "digest": action_digest(action), "decision": "cancel",
                    }))
                await self._graph.aupdate_state(self._config(thread_id), _terminal("cancelled", "Run cancelled."), as_node="terminal")
                return await self.state(thread_id)
            if current.get("status") == "running":
                await self._graph.aupdate_state(self._config(thread_id), _terminal("cancelled", "Run cancelled."), as_node="terminal")
                await self._audit.record(thread_id, "cancel", "cancelled")
                return await self.state(thread_id)
            if current:
                return current
            raise GraphServiceError("Unknown thread.")

    async def audit_events(self, thread_id: str) -> list[dict]:
        self._config(thread_id)
        return await self._audit.events(thread_id)

    async def close(self) -> None:
        self._closed = True
        tasks = [t for t in self._running.values() if t is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
