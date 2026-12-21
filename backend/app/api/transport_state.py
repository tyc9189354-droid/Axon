"""Public checkpoint shape and strict JSON field decoding."""
from __future__ import annotations


def _public_state(state: dict, seq_id: int) -> dict:
    """Do not serialize provider metadata, exception objects or hidden state."""
    keys = ("thread_id", "active_skills", "task_plan", "current_agent", "artifacts",
            "iteration_count", "coder_retry_count", "error_context", "pending_action",
            "status", "mode", "final_answer")
    result = {key: state[key] for key in keys if key in state}
    messages = []
    for message in state.get("messages", []):
        if isinstance(message, dict):
            role, content = message.get("role"), message.get("content")
        else:
            kind = getattr(message, "type", "")
            role = {"human": "user", "ai": "assistant", "system": "system"}.get(kind)
            content = getattr(message, "content", None)
        if role in ("user", "assistant", "system") and isinstance(content, str):
            messages.append({"role": role, "content": content})
    result["messages"] = messages
    result["seq_id"] = seq_id
    return result


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON property")
        result[key] = value
    return result
