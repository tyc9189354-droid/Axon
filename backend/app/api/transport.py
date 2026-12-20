"""Authenticated local-session HTTP and JSON WebSocket transport.

The session token is the authority for the single local desktop user (not a
multi-user authorization system). Only sequence counters, not event bodies,
are persisted; the checkpoint is the reconnect source of truth.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import stat
from uuid import UUID

import aiosqlite
import anyio
from fastapi import FastAPI, HTTPException, Request, WebSocket
from pydantic import ValidationError
from starlette.responses import FileResponse, JSONResponse
from starlette.websockets import WebSocketDisconnect

from app.protocol import CLIENT_MESSAGE_ADAPTER, CancelRequest, HitlResponse, RunRequest, ServerEvent
from app.security import is_allowed_origin, resolve_workspace_path, verify_bearer_token, verify_session_token
from app.memory.audit import action_digest

_MAX_FRAME = 64 * 1024
_MAX_QUEUE = 128
_AREAS = {"documents", "projects", "media_outputs"}
_DENIED_SUFFIXES = (".sqlite", ".sqlite3", ".db", ".sqlite-wal", ".sqlite-shm", ".sqlite3-wal", ".sqlite3-shm",
                    ".db-wal", ".db-shm", ".pem", ".key", ".p12", ".pfx", ".lance")
_DENIED_NAMES = {"axon.sqlite", "credentials", "credentials.json", "secrets.json", "id_rsa", "id_ed25519"}


class QueryRedactor(logging.Filter):
    """Uvicorn logs query strings, even on accepted WebSocket handshakes.

    Strip the entire query for protected paths before any handler sees it,
    including unusual percent encodings and invalid tokens.
    """
    @staticmethod
    def _redact(value):
        if isinstance(value, str):
            import re
            return re.sub(r"(/[^\s\"']*?\?)[^\s\"']*", r"\1[redacted]", value)
        return value

    def filter(self, record):
        record.msg = self._redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._redact(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: self._redact(v) for k, v in record.args.items()}
        return True


def _origin_ok(connection) -> bool:
    values = connection.headers.getlist("origin")
    return not values or (len(values) == 1 and is_allowed_origin(values[0]))


def _query_token(connection, expected) -> bool:
    tokens = connection.query_params.getlist("token")
    return len(tokens) == 1 and verify_session_token(tokens[0], expected)


def _bearer(request, expected) -> bool:
    values = request.headers.getlist("authorization")
    return len(values) == 1 and verify_bearer_token(values[0], expected)


def _require(request: Request, *, query: bool = False) -> None:
    if not _origin_ok(request):
        raise HTTPException(403, "Origin is not allowed.")
    if not (_query_token(request, request.app.state.session_token) if query else
            _bearer(request, request.app.state.session_token)):
        raise HTTPException(401, "A valid session token is required.",
                            headers={"WWW-Authenticate": "Bearer"})


def _thread_id(value: str) -> str:
    normalized = str(UUID(value))
    if normalized != value:
        raise ValueError("Noncanonical thread UUID")
    return normalized


def safe_file(root: Path, database: Path, relative: str) -> Path:
    """Expose only ordinary workspace content, not caches/credentials/checkpoint.

    Deny symlinks and multi-link files even inside permitted directories. The
    local workspace must be trusted against concurrent filesystem races: the
    native FileResponse does not atomically retain an open descriptor.
    """
    if len(relative) > 1024:
        raise ValueError("Invalid file path")
    parts = [p for p in relative.split("/") if p not in ("", ".")]
    if len(parts) < 2 or parts[0] not in _AREAS:
        raise ValueError("Not an exposed workspace area")
    for part in parts:
        name = part.casefold()
        if name.startswith(".") or name in _DENIED_NAMES or name.endswith(_DENIED_SUFFIXES):
            raise ValueError("Private file path")
    target = resolve_workspace_path(root, relative, require_exists=True)
    lexical = root
    for part in parts:
        lexical /= part
        if lexical.is_symlink() or lexical.is_junction():
            raise ValueError("Linked paths are not served")
    if not target.is_relative_to(root / parts[0]) or target != lexical:
        raise ValueError("Invalid exposed file path")
    if target in (database, Path(str(database) + "-wal"), Path(str(database) + "-shm"),
                  Path(str(database) + "-journal")):
        raise ValueError("Internal database")
    info = target.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Not a regular unlinked file")
    return target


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


class Transport:
    def __init__(self, graph, conn: aiosqlite.Connection, root: Path, database: Path):
        self.graph = graph
        self.conn = conn
        self.root = root
        self.database = database
        self.peers: set[Peer] = set()
        self.known: set[str] = set()
        self.jobs: dict[str, asyncio.Task] = {}
        self.cancelling: set[str] = set()
        self.finishing: set[str] = set()
        self._event_lock = asyncio.Lock()
        self._closed = False

    async def setup(self):
        await self.conn.execute("CREATE TABLE IF NOT EXISTS axon_event_sequences (thread_id TEXT PRIMARY KEY, seq INTEGER NOT NULL)")
        await self.conn.commit()

    async def sequence(self, thread: str) -> int:
        async with self._event_lock:
            async with self.conn.execute("SELECT seq FROM axon_event_sequences WHERE thread_id=?", (thread,)) as cursor:
                row = await cursor.fetchone()
            return row[0] if row else 0

    async def emit(self, thread: str, kind: str, payload: dict, peer: Peer | None = None):
        # Increment and enqueue under one lock; maintain ordering per thread.
        # Shield commit to keep the connection usable even on cancelled runs.
        async def transaction():
            async with self._event_lock:
                try:
                    async with self.conn.execute(
                        "INSERT INTO axon_event_sequences(thread_id,seq) VALUES(?,1) "
                        "ON CONFLICT(thread_id) DO UPDATE SET seq=seq+1 RETURNING seq", (thread,)
                    ) as cursor:
                        seq = (await cursor.fetchone())[0]
                    event = ServerEvent(thread_id=UUID(thread), seq_id=seq, event_type=kind,
                                        timestamp=datetime.now(timezone.utc), payload=payload).model_dump(mode="json")
                    await self.conn.commit()
                except BaseException:
                    await self.conn.rollback()
                    raise
                for recipient in ([peer] if peer is not None else tuple(self.peers)):
                    recipient.enqueue(event)
        task = asyncio.create_task(transaction())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            # ASGI servers (and Starlette TestClient) can cancel an entire
            # AnyIO scope, not just deliver one asyncio cancellation. Finish
            # the durable transaction under a shield before unwinding.
            with anyio.CancelScope(shield=True):
                await task
            raise

    async def error(self, thread: str, message: str, peer: Peer | None = None):
        await self.emit(thread, "error", {"message": message}, peer)

    async def restored(self, peer: Peer):
        # A state GET registers previously checkpointed thread IDs; live
        # threads are already known. The new authenticated socket can obtain
        # the exact current pending action, not stale retained event bodies.
        for thread in tuple(self.known):
            if thread in self.jobs or thread in self.cancelling:
                continue
            state = await self.graph.state(thread)
            if state.get("status") == "awaiting_approval" and state.get("pending_action"):
                await self.emit(thread, "hitl_required", {"pending_action": state["pending_action"]}, peer)

    async def _final(self, thread: str, state: dict, prior_artifacts: list):
        status = state.get("status")
        if status == "awaiting_approval" and state.get("pending_action"):
            await self.emit(thread, "hitl_required", {"pending_action": state["pending_action"]})
            return
        for artifact in state.get("artifacts", []):
            if artifact not in prior_artifacts:
                await self.emit(thread, "artifact_created", {"artifact": artifact})
        if status == "cancelled":
            await self.emit(thread, "cancelled", {"status": status})
        elif status == "completed":
            answer = state.get("final_answer")
            if isinstance(answer, str) and answer:
                # No provider streaming API in Phase 3: a single final chunk.
                await self.emit(thread, "token_stream", {"text": answer})
            await self.emit(thread, "done", {"status": status})
        elif status == "rejected":
            await self.emit(thread, "done", {"status": status})
        else:
            await self.error(thread, "Run did not complete successfully.")

    def launch(self, thread: str, operation, *, initial: bool = False):
        if self._closed or thread in self.jobs or thread in self.cancelling:
            return False
        self.known.add(thread)

        async def run():
            async def progress(kind, payload):
                await self.emit(thread, kind, payload)
            try:
                previous = await self.graph.state(thread)
                previous_artifacts = previous.get("artifacts", [])
                if initial:
                    await self.emit(thread, "node_start", {"agent": "supervisor"})
                state = await operation(progress)
                # Keep the job slot until final events are committed/enqueued.
                # A subsequent dispatch may wait for this short finalization.
                self.finishing.add(thread)
                await self._final(thread, state, previous_artifacts)
            except asyncio.CancelledError:
                raise
            except Exception:
                await self.error(thread, "Run/action rejected or failed.")
            finally:
                self.finishing.discard(thread)
                if self.jobs.get(thread) is asyncio.current_task():
                    self.jobs.pop(thread, None)

        self.jobs[thread] = asyncio.create_task(run())
        return True

    async def cancel(self, thread: str, peer: Peer):
        if thread in self.cancelling:
            await self.error(thread, "Cancellation is already in progress.", peer)
            return
        self.cancelling.add(thread)
        try:
            task = self.jobs.get(thread)
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            current = await self.graph.state(thread)
            if not current and task is not None and task.cancelled():
                # Confirmed stopped before LangGraph created the checkpoint.
                await self.emit(thread, "cancelled", {"status": "cancelled", "checkpoint_created": False})
                return
            state = await self.graph.cancel(thread)
            if state.get("status") == "cancelled":
                await self.emit(thread, "cancelled", {"status": "cancelled"})
            else:
                await self.error(thread, "There is no active run to cancel.", peer)
        except Exception:
            await self.error(thread, "Cancellation could not be confirmed.", peer)
        finally:
            self.cancelling.discard(thread)

    async def dispatch(self, peer: Peer, message):
        thread = str(message.thread_id)
        # A client may receive a HITL/terminal event just before the publisher's
        # coroutine returns. Wait only for final publication, never inference.
        if thread in self.finishing:
            task = self.jobs.get(thread)
            if task is not None:
                await asyncio.shield(task)
        if isinstance(message, RunRequest):
            if (not message.prompt.strip() or len(message.prompt) > 8000 or len(message.active_skills) > 32
                    or len(message.attachments) > 4 or any(len(s) > 128 for s in message.active_skills)):
                await self.error(thread, "Invalid run bounds.", peer)
                return
            try:
                for attachment in message.attachments:
                    file = safe_file(self.root, self.database, attachment)
                    if not file.is_relative_to(self.root / "documents"):
                        raise ValueError("Invalid document attachment")
            except (ValueError, OSError, RuntimeError):
                await self.error(thread, "Attachment is unavailable or unsafe.", peer)
                return
            if not self.launch(thread, lambda callback: self.graph.start(
                thread, message.prompt, mode=message.mode, active_skills=message.active_skills,
                attachments=message.attachments, event_callback=callback), initial=True):
                await self.error(thread, "Another run is active.", peer)
        elif isinstance(message, HitlResponse):
            identity = peer.offered.get(thread)
            if thread in peer.consumed or identity is None or (message.feedback and len(message.feedback) > 2000):
                await self.error(thread, "No approval was offered on this connection.", peer)
                return
            state = await self.graph.state(thread)
            action = state.get("pending_action")
            if (state.get("status") != "awaiting_approval" or not isinstance(action, dict)
                    or (action.get("action_id"), action_digest(action)) != identity):
                peer.consumed.add(thread)
                await self.error(thread, "Approval is stale.", peer)
                return
            peer.consumed.add(thread)
            if not self.launch(thread, lambda callback: self.graph.resume(
                    thread, identity[0], approve=(message.decision == "approve"), event_callback=callback)):
                await self.error(thread, "Another run is active.", peer)
        elif isinstance(message, CancelRequest):
            # A client disconnect after sending an explicit cancel must not
            # interrupt the checkpoint cancellation halfway through.
            with anyio.CancelScope(shield=True):
                await self.cancel(thread, peer)

    async def socket(self, socket: WebSocket):
        await socket.accept()
        peer = Peer(socket)
        self.peers.add(peer)

        async def read():
            await self.restored(peer)
            while True:
                frame = await socket.receive()
                if frame["type"] == "websocket.disconnect":
                    return
                raw = frame.get("text")
                if not isinstance(raw, str) or len(raw.encode("utf-8")) > _MAX_FRAME:
                    await socket.close(code=1009 if isinstance(raw, str) else 1003)
                    return
                thread = None
                try:
                    payload = json.loads(raw, object_pairs_hook=_unique_fields)
                    if not isinstance(payload, dict):
                        raise ValueError()
                    thread = _thread_id(payload.get("thread_id", ""))
                    message = CLIENT_MESSAGE_ADAPTER.validate_python(payload)
                except (ValidationError, ValueError, TypeError, AttributeError, RecursionError):
                    if thread:
                        await self.error(thread, "Invalid client message.", peer)
                        continue
                    await socket.close(code=1008)
                    return
                await self.dispatch(peer, message)

        try:
            # ASGI request lifetime uses AnyIO cancellation scopes. A raw
            # asyncio.wait/finally-gather can be re-cancelled at a checkpoint
            # during shutdown and leak an unrelated CancelledError or peer
            # task. Structured sibling cancellation joins both tasks even
            # when the request scope itself is cancelled (e.g. disconnect).
            async with anyio.create_task_group() as pair:
                async def until_disconnect(operation):
                    try:
                        await operation()
                    except (WebSocketDisconnect, OSError, anyio.BrokenResourceError, anyio.ClosedResourceError):
                        # Socket closed by peer or ASGI receive/send stream.
                        pass
                    finally:
                        pair.cancel_scope.cancel()

                pair.start_soon(until_disconnect, read)
                pair.start_soon(until_disconnect, peer.writer)
        finally:
            self.peers.discard(peer)
            # An ordinary disconnect leaves in-progress work and checkpoints
            # intact, enabling state restoration. Explicit cancel stops work.

    async def close(self):
        self._closed = True
        tasks = tuple(self.jobs.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


def install_routes(application: FastAPI) -> None:
    @application.get("/api/skills")
    async def skills(request: Request):
        _require(request)
        return JSONResponse(request.app.state.skill_registry.metadata(), headers={"Cache-Control": "no-store"})

    @application.get("/api/threads/{thread_id}/state")
    async def state(request: Request, thread_id: str):
        _require(request)
        try:
            thread_id = _thread_id(thread_id)
        except ValueError:
            raise HTTPException(400, "Invalid thread ID.") from None
        hub = request.app.state.transport
        # Read seq before the checkpoint, not after it. A concurrent event
        # cannot advance the watermark past an older state snapshot.
        watermark = await hub.sequence(thread_id)
        current = await hub.graph.state(thread_id)
        if not current:
            raise HTTPException(404, "Thread does not exist.")
        hub.known.add(thread_id)
        return JSONResponse(_public_state(current, watermark), headers={"Cache-Control": "no-store"})

    @application.get("/api/files")
    async def files(request: Request):
        _require(request, query=True)
        paths = request.query_params.getlist("path")
        if len(paths) != 1:
            raise HTTPException(400, "A single relative path is required.")
        hub = request.app.state.transport
        try:
            target = safe_file(hub.root, hub.database, paths[0])
        except (ValueError, OSError, RuntimeError):
            raise HTTPException(404, "File unavailable.") from None
        # Attachment disposition prevents same-origin execution of workspace
        # HTML/SVG; native Range behavior is supplied by Starlette.
        return FileResponse(target, filename=target.name, content_disposition_type="attachment",
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @application.websocket("/ws/agent")
    async def agent(socket: WebSocket):
        if not _origin_ok(socket) or not _query_token(socket, socket.app.state.session_token):
            await socket.close(code=1008)
            return
        await socket.app.state.transport.socket(socket)
