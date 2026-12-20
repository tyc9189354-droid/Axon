"""Fail-closed session-token checks and an exact CORS origin allowlist."""

from __future__ import annotations

import hmac
import re

ALLOWED_CORS_ORIGINS: tuple[str, ...] = (
    "tauri://localhost",
    "http://tauri.localhost",
    "http://localhost:1420",
)

# RFC 6750 bearer token characters, compatible with URL-safe random tokens.
# Do not accept whitespace, comma-joined header values, or controls.
_TOKEN_FORMAT = re.compile(r"[A-Za-z0-9._~+/\-]+=*")
_BEARER_FORMAT = re.compile(r"Bearer +([A-Za-z0-9._~+/\-]+=*)", re.IGNORECASE | re.ASCII)


def _valid_token(value: str | None) -> bool:
    return isinstance(value, str) and _TOKEN_FORMAT.fullmatch(value) is not None


def verify_session_token(provided: str | None, expected: str | None) -> bool:
    """Compare a query/header token without trimming or logging either value.

    A missing, empty, malformed, or unset server-side token never authorizes.
    Entropy is a separate requirement of the trusted token generator.
    """
    if not _valid_token(provided) or not _valid_token(expected):
        return False
    assert provided is not None and expected is not None
    return hmac.compare_digest(provided.encode("ascii"), expected.encode("ascii"))


def verify_bearer_token(authorization: str | None, expected: str | None) -> bool:
    """Validate Authorization: Bearer TOKEN; scheme is case-insensitive."""
    if not isinstance(authorization, str):
        return False
    match = _BEARER_FORMAT.fullmatch(authorization)
    return match is not None and verify_session_token(match.group(1), expected)


def is_allowed_origin(origin: str | None) -> bool:
    """Exact origin check (also usable during a WebSocket handshake).

    An absent origin is not trusted by this helper. Callers must independently
    authenticate non-browser clients; CORS does not replace authentication.
    """
    return origin in ALLOWED_CORS_ORIGINS
