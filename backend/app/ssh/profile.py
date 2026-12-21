"""SSH profile validation and pinned public host identity parsing."""
from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import re
import struct

_USER_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\Z")
_HOST_LABEL_RE = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\Z")
_KEY_RE = re.compile(r"ssh-ed25519 ([A-Za-z0-9+/]+={0,2})(?: [^\r\n\x00-\x1f\x7f]{1,200})?\Z")

class SSHSetupError(ValueError):
    """Sanitized onboarding errors, never including keys, paths or raw output."""


def _host(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 253 or "%" in value:
        raise SSHSetupError("Invalid remote host.")
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if all(_HOST_LABEL_RE.fullmatch(part) for part in value.split(".")):
            return value.lower()
        raise SSHSetupError("Invalid remote host.") from None


def _public_key(value: str) -> tuple[str, str]:
    # A canonical OpenSSH Ed25519 public blob contains exactly two bstrings:
    # the 11-byte algorithm and the 32-byte public key. No authorized_keys
    # options, host aliases, comments containing commands or other algorithms.
    if not isinstance(value, str) or len(value) > 512:
        raise SSHSetupError("An Ed25519 public key is required.")
    match = _KEY_RE.fullmatch(value.strip(" \t\r\n"))
    if not match:
        raise SSHSetupError("An Ed25519 public key is required.")
    try:
        raw = base64.b64decode(match.group(1), validate=True)
    except (ValueError, binascii.Error):
        raise SSHSetupError("An Ed25519 public key is required.") from None
    if len(raw) != 51 or raw[:15] != struct.pack(">I", 11) + b"ssh-ed25519" or raw[15:19] != struct.pack(">I", 32):
        raise SSHSetupError("An Ed25519 public key is required.")
    key = "ssh-ed25519 " + base64.b64encode(raw).decode("ascii")
    fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")
    return key, fingerprint


def _profile(host: str, user: str, port: int, host_key: str, fingerprint: str) -> dict:
    host = _host(host)
    if host in {"github.com", "ssh.github.com"}:
        raise SSHSetupError("Use the separately opt-in GitHub setup for GitHub.")
    if not isinstance(user, str) or not _USER_RE.fullmatch(user):
        raise SSHSetupError("Invalid remote account name.")
    if type(port) is not int or not 1 <= port <= 65535:
        raise SSHSetupError("Invalid SSH port.")
    key, expected = _public_key(host_key)
    if not isinstance(fingerprint, str) or fingerprint != expected:
        raise SSHSetupError("Host key fingerprint does not match the supplied verified fingerprint.")
    return {"host": host, "user": user, "port": port, "host_key": key, "fingerprint": expected}
