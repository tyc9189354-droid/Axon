"""Coder planning: propose only bounded tools; all effects require HITL."""
import json
from pathlib import Path

from app.config import ModelRouter
from app.tools.code_tools import CoderToolError, prepare_operation


async def coder_plan(router: ModelRouter, state: dict) -> str:
    reply = await router.complete(
        [
            {"role": "system", "content": (
                "Draft a concise programming plan, OR propose exactly one Coder action as plain JSON. "
                "Allowed operation shapes are {\"op\":\"mkdir\"|\"read\"|\"delete\"|\"venv_info\"|"
                "\"syntax_check\",\"path\":\"projects/name/file\"} or "
                "{\"op\":\"write\",\"path\":\"projects/name/file\",\"content\":\"UTF-8 text\"}. "
                "mkdir and venv_info accept project directories. syntax_check accepts only .py. "
                "All actions require user approval; never claim execution before approval. "
                "Arbitrary commands, running user source code, dependency installation and network are disabled. "
                "Never output credentials. Follow project-relative path boundaries."
            )},
            {"role": "user", "content": state["current_task"]},
        ],
        mode=state["mode"],
        role="coder",
    )
    # Preserve complete bounded JSON (never parse a truncated action). Plain
    # planning output remains bounded by the existing 4,000 character contract.
    result = reply.content
    if result.lstrip().startswith("{"):
        if len(result) > 100_000:
            raise CoderToolError("Oversized Coder proposal.")
        return result
    return result[:4000]


def prepare_coder_action(result: str, state: dict, workspace_root: str | Path) -> dict | None:
    """Plain planning text remains plan-only; malformed JSON fails closed."""
    if not result.lstrip().startswith("{"):
        return None
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate operation parameters")
            result[key] = value
        return result

    try:
        raw = json.loads(result, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        raise CoderToolError("Invalid Coder action proposal.") from None
    return prepare_operation(raw, state["thread_id"], workspace_root)
