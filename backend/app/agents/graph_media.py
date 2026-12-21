"""Media graph adapter; actual skill runtime remains explicitly lazy-loaded."""
from __future__ import annotations

import asyncio
from pathlib import Path
import stat
from uuid import UUID, uuid4

from app.agents.graph_shared import GraphServiceError, _terminal
from app.agents.state import GraphAgentState, MAX_ITERATIONS
from app.security import resolve_workspace_path
from app.skills.registry import SkillRegistryError

MAX_MEDIA_PROMPT = 2000
MEDIA_KIND = "media_cloud_generation"


def _media_prompt(prompt: str) -> str:
    value = prompt.strip()
    parts = value.split(maxsplit=1)
    if parts and parts[0] == "/media":
        value = parts[1].strip() if len(parts) == 2 else ""
    if not value or len(value) > MAX_MEDIA_PROMPT or any(ord(c) < 32 and c not in "\n\t" for c in value):
        raise GraphServiceError("A nonempty bounded media prompt is required.")
    return value


def _validate_media_artifacts(root: Path, artifacts: object) -> list[dict]:
    """Accept only real, ordinary media files in the dedicated workspace area."""
    if not isinstance(artifacts, list) or not 1 <= len(artifacts) <= 8:
        raise ValueError("Invalid media artifact references")
    seen = set()
    suffixes = {"image": ".png", "video": ".mp4", "text": ".srt"}
    has_video = False
    root = root.resolve(strict=True)
    for item in artifacts:
        if not isinstance(item, dict) or set(item) != {"type", "rel_path", "description"}:
            raise ValueError("Invalid media artifact reference")
        kind, relative, description = item["type"], item["rel_path"], item["description"]
        if (not isinstance(kind, str) or kind not in suffixes
            or not isinstance(relative, str) or len(relative) > 512
            or not isinstance(description, str) or len(description) > 500):
            raise ValueError("Invalid media artifact fields")
        parts = relative.split("/")
        if (len(parts) != 3 or parts[0] != "media_outputs"
            or str(UUID(parts[1])) != parts[1]
            or parts[-1].startswith(".") or relative in seen
            or Path(parts[-1]).suffix.lower() != suffixes[kind]):
            raise ValueError("Invalid media artifact location")
        path = resolve_workspace_path(root, relative, require_exists=True)
        lexical = root
        for part in parts:
            lexical /= part
            if lexical.is_symlink() or lexical.is_junction():
                raise ValueError("Linked media output")
        info = path.stat()
        if path != lexical or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
            raise ValueError("Invalid media output file")
        seen.add(relative)
        has_video |= kind == "video"
    if not has_video:
        raise ValueError("Media output did not include a video")
    return artifacts


def create_media_nodes(registry, audit, workspace_root, limit):
    def media_runtime(state: GraphAgentState):
        if state.get("attachments") or "media" not in state["active_skills"]:
            raise SkillRegistryError("Media is not explicitly active or has attachments")
        loaded = registry.load("media", active_skills=state["active_skills"])
        module = loaded.module
        if not callable(getattr(module, "generate_media", None)) or not callable(getattr(module, "cloud_configured", None)):
            raise SkillRegistryError("Media runtime unavailable")
        return module

    async def run_media(state: GraphAgentState, module, *, cloud_allowed: bool, count: int, action_id: str | None = None):
        event = MEDIA_KIND if cloud_allowed else "media_local_generation"
        await audit.record(state["thread_id"], event, "started", action_id)
        try:
            generated = await module.generate_media(
                workspace_root, thread_id=state["thread_id"], prompt=_media_prompt(state["prompt"]),
                cloud_allowed=cloud_allowed,
            )
            artifacts = _validate_media_artifacts(workspace_root, generated)
        except asyncio.CancelledError:
            await audit.record(state["thread_id"], event, "cancelled", action_id)
            raise
        except Exception:
            await audit.record(state["thread_id"], event, "failed", action_id)
            return _terminal("failed", "Media generation failed. Check the optional media prerequisites.", count)
        await audit.record(state["thread_id"], event, "completed", action_id)
        summary = "Media generation completed. Output files are available in the workspace."
        return {
            **_terminal("completed", summary, count),
            "artifacts": [*state["artifacts"], *artifacts],
            "observations": [*state["observations"], {"route": "skill:media", "status": "completed", "summary": summary}],
        }

    async def media(state: GraphAgentState, count: int):
        try:
            module = media_runtime(state)
            prompt = _media_prompt(state["prompt"])
            paid = state["mode"] != "local_only" and module.cloud_configured()
        except Exception:
            await audit.record(state["thread_id"], "skill:media", "unavailable")
            return _terminal("failed", "Media is unavailable or the request is invalid.", count)
        if paid:
            if count >= MAX_ITERATIONS:
                return _terminal("failed", "The agent iteration limit was reached.", count)
            action = {"kind": MEDIA_KIND, "action_id": str(uuid4()),
                      "thread_id": state["thread_id"], "prompt": prompt}
            await audit.record(state["thread_id"], MEDIA_KIND, "approval_required", action["action_id"])
            return {"pending_action": action, "status": "awaiting_approval", "iteration_count": count}
        return await run_media(state, module, cloud_allowed=False, count=count)

    async def media_effect(state: GraphAgentState):
        stopped = await limit(state)
        if stopped:
            return stopped
        count = state["iteration_count"] + 1
        action = state["pending_action"]
        try:
            module = media_runtime(state)
            if (
                not action or set(action) != {"kind", "action_id", "thread_id", "prompt"}
                or action.get("kind") != MEDIA_KIND or action.get("thread_id") != state["thread_id"]
                or action.get("prompt") != _media_prompt(state["prompt"])
                or state["mode"] == "local_only" or not await audit.claim_effect(action)
            ):
                return _terminal("failed", "Media approval unavailable or already consumed.", count)
        except Exception:
            return _terminal("failed", "Media approval unavailable or already consumed.", count)
        return await run_media(state, module, cloud_allowed=True, count=count, action_id=action["action_id"])

    return media, media_effect
