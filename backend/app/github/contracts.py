"""Shared GitHub identifiers, path policy and transfer limits."""
from __future__ import annotations

import hashlib
import re

API = "https://api.github.com"
LOGIN = "https://github.com"
MAX_FILE = 1024 * 1024
MAX_FILES = 20
MAX_TOTAL = 5 * MAX_FILE
MAX_RESPONSE = 8 * MAX_FILE
SHA = re.compile(r"[0-9a-f]{40}")
OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}")
CLIENT = re.compile(r"[A-Za-z0-9_.-]{8,128}")
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")


class SyncError(ValueError):
    pass


def matching(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def repo_name(owner, repo):
    if not matching(owner, OWNER) or not matching(repo, REPO) or repo in {".", ".."}:
        raise SyncError("Invalid GitHub repository.")
    return f"{owner}/{repo}"


def branch_name(branch):
    if not matching(branch, BRANCH) or ".." in branch or any(
            p in {"", ".", ".."} or p.startswith(".") or p.endswith((".", ".lock"))
            for p in branch.split("/")):
        raise SyncError("Invalid GitHub branch.")
    return branch


def safe_path(path):
    if not isinstance(path, str) or len(path) > 240 or any(p in {"", ".", ".."} for p in path.split("/")):
        raise SyncError("Invalid repository file path.")
    # Portable, non-linked workspace paths. Deliberately exclude control and
    # credential directories from both pull and push to reduce accidental leaks.
    lowered = [p.casefold() for p in path.split("/")]
    if any(p in {".git", ".ssh", ".venv", "node_modules", ".axon-signing", "__pycache__",
                 ".npmrc", ".pypirc", ".netrc", "id_ed25519", "id_rsa"}
           or p.startswith(".env") or p.endswith((".pem", ".key", ".p12", ".pfx", ".p8"))
           for p in lowered):
        raise SyncError("Credential or internal path is not supported.")
    return path


def digest(data):
    return None if data is None else hashlib.sha256(data).hexdigest()
