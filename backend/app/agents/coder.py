"""Phase 2 model-only coder; never executes, writes or installs anything."""
from app.config import ModelRouter


async def coder_plan(router: ModelRouter, state: dict) -> str:
    reply = await router.complete(
        [
            {"role": "system", "content": "Draft a concise programming plan only. You cannot edit files or run commands or tests; do not claim you did."},
            {"role": "user", "content": state["current_task"]},
        ],
        mode=state["mode"],
        role="coder",
    )
    return reply.content[:4000]
