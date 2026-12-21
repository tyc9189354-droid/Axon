"""Shared graph terminal state and sanitized errors."""
from __future__ import annotations

class GraphServiceError(ValueError):
    """Public errors do not include raw provider or tool output."""


def _terminal(status: str, answer: str, count: int | None = None) -> dict:
    update = {
        "status": status, "route": "finish", "current_agent": "supervisor",
        "pending_action": None, "final_answer": answer,
        "messages": [{"role": "assistant", "content": answer}],
    }
    if count is not None:
        update["iteration_count"] = count
    return update
