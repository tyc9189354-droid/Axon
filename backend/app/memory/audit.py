"""Persistent one-shot approval/effect claims and redacted audit metadata.

No prompt, model output, credentials, file contents or raw error text is stored
in audit rows. The checkpoint itself is local conversation state.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json

import aiosqlite


def action_digest(action: dict) -> str:
    return hashlib.sha256(json.dumps(action, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class AuditStore:
    def __init__(self, conn: aiosqlite.Connection):
        self.conn = conn
        self._lock = asyncio.Lock()

    async def setup(self) -> None:
        await self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS axon_approvals (
                action_id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                digest TEXT NOT NULL,
                decision TEXT NOT NULL,
                effect_claimed INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS axon_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                thread_id TEXT NOT NULL,
                event TEXT NOT NULL,
                action_id TEXT,
                outcome TEXT NOT NULL
            );
        """)
        await self.conn.commit()

    async def _durable_write(self, operation):
        # A cancelled graph must not leave half a transaction on this shared
        # audit connection. Complete or roll back the write before propagating
        # cancellation. The caller must still re-check its approval state.
        async def transaction():
            async with self._lock:
                try:
                    result = await operation()
                    await self.conn.commit()
                    return result
                except BaseException:
                    await self.conn.rollback()
                    raise

        task = asyncio.create_task(transaction())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise

    async def record(self, thread_id: str, event: str, outcome: str, action_id: str | None = None) -> None:
        await self._durable_write(lambda: self._record(thread_id, event, outcome, action_id))

    async def _record(self, thread_id, event, outcome, action_id):
        await self.conn.execute(
            "INSERT INTO axon_audit(timestamp,thread_id,event,action_id,outcome) VALUES(?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(), thread_id, event, action_id, outcome),
        )

    async def decide(self, action: dict, decision: str) -> bool:
        """Atomically accept a decision once, before any graph resume."""
        async def operation():
            async with self.conn.execute(
                "INSERT OR IGNORE INTO axon_approvals(action_id,thread_id,digest,decision) VALUES(?,?,?,?)",
                (action["action_id"], action["thread_id"], action_digest(action), decision),
            ) as cursor:
                inserted = cursor.rowcount == 1
            if inserted:
                await self._record(action["thread_id"], "hitl_decision", decision, action["action_id"])
            return inserted

        return await self._durable_write(operation)

    async def decision_matches(self, action: dict, decision: str) -> bool:
        async with self._lock:
            async with self.conn.execute(
                "SELECT decision FROM axon_approvals WHERE action_id=? AND thread_id=? AND digest=?",
                (action["action_id"], action["thread_id"], action_digest(action)),
            ) as cursor:
                row = await cursor.fetchone()
            return row is not None and row[0] == decision

    async def claim_effect(self, action: dict) -> bool:
        """A process crash after claim fails closed; never retry a claimed effect."""
        async def operation():
            async with self.conn.execute(
                """UPDATE axon_approvals SET effect_claimed=1 WHERE action_id=?
                   AND thread_id=? AND digest=? AND decision='approve' AND effect_claimed=0""",
                (action["action_id"], action["thread_id"], action_digest(action)),
            ) as cursor:
                claimed = cursor.rowcount == 1
            if claimed:
                event = {
                    "coder_tool": "coder_tool",
                    "media_cloud_generation": "media_cloud_generation",
                }.get(action.get("kind"), "escalation")
                await self._record(action["thread_id"], event, "claimed", action["action_id"])
            return claimed

        return await self._durable_write(operation)

    async def events(self, thread_id: str) -> list[dict]:
        async with self._lock:
            async with self.conn.execute(
                "SELECT event,action_id,outcome FROM axon_audit WHERE thread_id=? ORDER BY id", (thread_id,)
            ) as cursor:
                rows = await cursor.fetchall()
        return [{"event": r[0], "action_id": r[1], "outcome": r[2]} for r in rows]
