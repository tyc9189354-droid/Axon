"""Bounded socket queue and one-use HITL capability."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from fastapi import WebSocket
from app.memory.audit import action_digest

_MAX_QUEUE = 128


@dataclass(eq=False)
class Peer:
    socket: WebSocket
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=_MAX_QUEUE))
    # A socket can expose exactly one identity / thread for approval, even if
    # the action was cancelled. A later identity requires a fresh connection.
    offered: dict[str, tuple[str, str]] = field(default_factory=dict)
    consumed: set[str] = field(default_factory=set)
    overflow: bool = False

    def enqueue(self, event: dict) -> None:
        if self.overflow:
            return
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            self.overflow = True
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(None)

    async def writer(self):
        while True:
            event = await self.queue.get()
            if event is None:
                await self.socket.close(code=1013)
                return
            thread = event["thread_id"]
            identity = None
            if event["event_type"] == "hitl_required":
                action = event["payload"].get("pending_action")
                if not isinstance(action, dict) or not isinstance(action.get("action_id"), str):
                    continue
                identity = (action["action_id"], action_digest(action))
                if thread in self.offered and (self.offered[thread] != identity or thread in self.consumed):
                    # No action_id on v1.6 client message: old frames must not
                    # gain an approval capability for a different action.
                    await self.socket.close(code=1008)
                    return
            await self.socket.send_json(event)
            if identity is not None:
                self.offered[thread] = identity
