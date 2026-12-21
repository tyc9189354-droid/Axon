"""Local transport auth, query redaction and exposed file boundaries."""
from __future__ import annotations

import logging
from pathlib import Path
import stat
from uuid import UUID

from fastapi import HTTPException, Request
from app.security import is_allowed_origin, resolve_workspace_path, verify_bearer_token, verify_session_token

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
