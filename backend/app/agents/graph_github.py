"""GitHub graph adapter, one-shot approval and serialized local effects."""
from __future__ import annotations

import asyncio
import json

from app.agents.graph_shared import _terminal
from app.agents.state import GraphAgentState


def create_github_nodes(router, registry, audit, workspace_root, github_manager, project_effect_lock, limit):
    async def github(state: GraphAgentState, count: int):
        try:
            module = registry.load("github", active_skills=state["active_skills"]).module
            async with project_effect_lock:
                action = await module.plan(router, github_manager, workspace_root, state)
            if "clarify" in action:
                return _terminal("completed", action["clarify"], count)
            await audit.record(state["thread_id"], "github_operation", "approval_required", action["action_id"])
            return {"pending_action":action,"status":"awaiting_approval","iteration_count":count}
        except Exception:
            await audit.record(state["thread_id"], "github_operation", "proposal_failed")
            return _terminal("failed", "GitHub proposal unavailable. Check login, installed Git, exact repository/branch and local mode for repairs.", count)

    async def github_effect(state: GraphAgentState):
        stopped = await limit(state)
        if stopped:
            return stopped
        count = state["iteration_count"] + 1
        action = state["pending_action"]
        if not action or action.get("kind") != "github_operation" or action.get("thread_id") != state["thread_id"] or "github" not in state["active_skills"] or github_manager is None or not await audit.claim_effect(action):
            return _terminal("failed", "GitHub approval unavailable or already consumed.", count)
        try:
            module = registry.load("github", active_skills=state["active_skills"]).module
            async with project_effect_lock:
                answer = await module.effect(github_manager, workspace_root, action, router)
            result = answer if isinstance(answer,str) else json.dumps(answer,ensure_ascii=False,indent=2)
            artifacts = []
            if len(result)>2000:
                from app.github.worktree import _path
                from app.tools.code_tools import _write
                rel = "projects/github_reports/" + action["action_id"] + ".txt"
                target = _path(workspace_root, rel)
                target.parent.mkdir(exist_ok=True)
                _write(_path(workspace_root, rel), result.encode("utf-8"), new=True)
                artifacts = [{"type":"text","rel_path":rel,"description":"GitHub operation output (untrusted data)"}]
            await audit.record(state["thread_id"], "github_operation", "completed", action["action_id"])
            return {**_terminal("completed", result[:2000] + ("\nFull output is available in the artifact." if artifacts else ""), count),
                    "artifacts":[*state["artifacts"],*artifacts]}
        except asyncio.CancelledError:
            await audit.record(state["thread_id"], "github_operation", "cancelled", action["action_id"])
            raise
        except Exception:
            await audit.record(state["thread_id"], "github_operation", "failed", action["action_id"])
            return _terminal("failed", "Approved GitHub operation failed or changed. Inspect repository status before retrying; no automatic retry.", count)

    return github, github_effect
