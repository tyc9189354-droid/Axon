"""Phase 2 model-only reader planning stub; no file, URL or RAG operations."""
from app.config import ModelRouter


async def reader_plan(router: ModelRouter, state: dict) -> str:
    reply = await router.complete(
        [
            {"role": "system", "content": "Draft a concise reading/research plan only. You cannot read files, URLs or execute tools; do not claim you did."},
            {"role": "user", "content": state["current_task"]},
        ],
        mode=state["mode"],
        role="reader",
    )
    return reply.content[:4000]
