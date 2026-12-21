"""Bounded Coder file tools and trusted, isolated Python diagnostics.

All actions are snapshots of an explicit operation, and require AuditStore's
durable one-shot HITL claim before execution. This is NOT an OS sandbox:
arbitrary project code, shell commands, installers and network tools cannot
be executed. A fresh venv runs only Axon's fixed, standard-library programs.
Concurrent external filesystem mutation by the same OS user is outside the
security boundary; the backend serializes its own file effects.
"""
from __future__ import annotations

import asyncio
from contextlib import suppress
import hashlib
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
from uuid import UUID, uuid4

from app.memory.audit import AuditStore, action_digest
from app.security.paths import WorkspacePathError, resolve_workspace_path
from app.security.process import (MAX_OUTPUT_BYTES, MAX_ERROR_CONTEXT, TIMEOUT_SECONDS,
                                  _WindowsJob, _BOOTSTRAP, _ProcessResult, _drain, _run_trusted_python)
from app.tools.errors import CoderToolError

MAX_FILE_BYTES = 256 * 1024
MAX_WRITE_BYTES = 16 * 1024
_OPERATIONS = frozenset({"mkdir", "read", "write", "delete", "venv_info", "syntax_check"})
_FILE_OPERATIONS = frozenset({"read", "write", "delete", "syntax_check"})
_FILE_LOCK = threading.RLock()
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _uuid(value: object) -> bool:
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _operation(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise CoderToolError("Expected a bounded Coder operation.")
    op = raw.get("op")
    if not isinstance(op, str) or op not in _OPERATIONS:
        raise CoderToolError("Unsupported Coder operation; arbitrary code execution is disabled.")
    keys = {"op", "path", "content"} if op == "write" else {"op", "path"}
    if set(raw) != keys:
        raise CoderToolError("Unexpected Coder operation parameters.")
    path = raw["path"]
    if not isinstance(path, str) or len(path) > 512:
        raise CoderToolError("Expected a portable project-relative path.")
    parts = path.split("/")
    if len(parts) < 2 or parts[0] != "projects" or any(not p or p.startswith(".") for p in parts):
        raise CoderToolError("Coder operations must target visible project paths.")
    if op in _FILE_OPERATIONS and len(parts) < 3:
        raise CoderToolError("A project file path is required.")
    if op == "venv_info" and len(parts) != 2:
        raise CoderToolError("A project directory is required for venv diagnostics.")
    if op == "syntax_check" and not path.endswith(".py"):
        raise CoderToolError("Only Python source can be syntax checked.")
    if op == "write":
        content = raw["content"]
        if not isinstance(content, str):
            raise CoderToolError("Writes require bounded UTF-8 text.")
        try:
            if len(content.encode("utf-8")) > MAX_WRITE_BYTES:
                raise CoderToolError("Writes require bounded UTF-8 text.")
        except UnicodeError:
            raise CoderToolError("Writes require bounded UTF-8 text.") from None
    return dict(raw)


def _unsafe(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE)


def _lstat(path: Path):
    try:
        result = path.lstat()
    except FileNotFoundError:
        return None
    if _unsafe(result):
        raise CoderToolError("Symlinks and reparse points are not supported by Coder tools.")
    return result


def _checked(root: Path, rel_path: str) -> tuple[Path, os.stat_result | None]:
    # Reject even internal symlinks, junctions and hard links: a projects/
    # alias into another workspace subtree must not broaden the boundary.
    root = root.resolve(strict=True)
    target = resolve_workspace_path(root, rel_path)
    lexical = root
    for part in rel_path.split("/"):
        lexical = lexical / part
        st = _lstat(lexical)
        if lexical != root / rel_path and st is not None and not stat.S_ISDIR(st.st_mode):
            raise CoderToolError("A project parent is not a directory.")
    if lexical != target:
        raise CoderToolError("Project path aliases are not permitted.")
    st = _lstat(target)
    if st is not None and not stat.S_ISDIR(st.st_mode):
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise CoderToolError("Only regular single-link project files are supported.")
    return target, st


def _read_file(path: Path, st: os.stat_result) -> bytes:
    # Nonblocking prevents FIFO replacement from stalling validation on POSIX.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino)
        ):
            raise CoderToolError("Project file changed during validation.")
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise CoderToolError("Project file exceeds Coder's bounded read size.")
    return data


def _snapshot(root: Path, operation: dict) -> tuple[Path, dict, bytes | None]:
    op = operation["op"]
    path, st = _checked(root, operation["path"])
    if st is None:
        if op not in ("write", "mkdir"):
            raise CoderToolError("The requested project target does not exist.")
        # The trusted projects root is provisioned by the application; a
        # standalone service may create its first project via approved mkdir.
        parent = _lstat(path.parent)
        if parent is None:
            if op != "mkdir" or path.parent != root / "projects":
                raise CoderToolError("Create the parent project directory first.")
            parent_snapshot = None
        elif not stat.S_ISDIR(parent.st_mode):
            raise CoderToolError("The project parent is not a directory.")
        else:
            parent_snapshot = [parent.st_dev, parent.st_ino]
        return path, {"kind": "missing", "parent": parent_snapshot}, None
    if op == "mkdir":
        raise CoderToolError("The requested project directory already exists.")
    if op == "venv_info":
        if not stat.S_ISDIR(st.st_mode):
            raise CoderToolError("The target is not a project directory.")
        return path, {"kind": "directory", "device": st.st_dev, "inode": st.st_ino}, None
    if not stat.S_ISREG(st.st_mode):
        raise CoderToolError("The target is not a project file.")
    data = _read_file(path, st)
    return path, {
        "kind": "file", "device": st.st_dev, "inode": st.st_ino,
        "mtime_ns": st.st_mtime_ns, "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }, data


def prepare_operation(raw: object, thread_id: str, workspace_root: str | Path) -> dict:
    """Validate and bind an operation to the exact existing file or absence.

    No writes, subprocesses or network access; reads are bounded and private.
    Content/proposal stays in authenticated local checkpoint and approval UI.
    """
    operation = _operation(raw)
    if not _uuid(thread_id):
        raise CoderToolError("Invalid Coder thread identity.")
    try:
        with _FILE_LOCK:
            _, precondition, _ = _snapshot(Path(workspace_root).resolve(strict=True), operation)
    except (OSError, RuntimeError, WorkspacePathError):
        raise CoderToolError("Project target could not be safely validated.") from None
    return {
        "action_id": str(uuid4()), "thread_id": thread_id, "kind": "coder_tool",
        "operation": operation, "precondition": precondition,
    }


def _write(path: Path, content: bytes, *, new: bool) -> None:
    # Existing files are atomically replaced; missing files are created with
    # O_EXCL (never implicitly overwrite if a competing writer appeared).
    if new:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        return
    fd, temporary = tempfile.mkstemp(prefix=".axon-write-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(temporary)


_CREATE_VENV = """
import sys, venv
venv.EnvBuilder(with_pip=False, symlinks=False).create(sys.argv[1])
"""
_VENV_INFO = """
import sys
print("Python " + ".".join(map(str, sys.version_info[:3])))
"""
_SYNTAX_CHECK = """
import sys
with open(sys.argv[1], "rb") as source:
    compile(source.read(), "<project-source>", "exec")
print("Syntax check passed")
"""


async def _diagnostic(project: Path, data: bytes | None) -> str:
    current = Path(sys.executable).resolve()
    deadline = asyncio.get_running_loop().time() + TIMEOUT_SECONDS
    with tempfile.TemporaryDirectory(prefix=".axon-venv-", dir=project) as temporary:
        base = Path(temporary)
        venv_dir = base / "venv"
        first = await _run_trusted_python(current, _CREATE_VENV, [str(venv_dir)], cwd=base)
        if first.returncode:
            raise CoderToolError("Could not create a fresh offline project venv.")
        interpreter = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise CoderToolError("Trusted Python diagnostic timed out.")
        if data is None:
            second = await _run_trusted_python(interpreter, _VENV_INFO, [], cwd=base, timeout=remaining)
        else:
            source = base / "source.py"
            source.write_bytes(data)
            second = await _run_trusted_python(interpreter, _SYNTAX_CHECK, [str(source)], cwd=base, timeout=remaining)
        if second.returncode:
            raise CoderToolError("Trusted syntax diagnostic failed." if data is not None else "Venv diagnostic failed.")
        return "Python syntax check passed without executing source." if data is not None else "Fresh offline project venv verified."


async def execute_coder_action(action: dict, workspace_root: str | Path, audit: AuditStore) -> dict:
    """Execute exactly one approved, unchanged action and return only safe refs."""
    if (
        not isinstance(action, dict)
        or set(action) != {"action_id", "thread_id", "kind", "operation", "precondition"}
        or action.get("kind") != "coder_tool"
        or not _uuid(action.get("thread_id")) or not _uuid(action.get("action_id"))
        or not isinstance(action.get("precondition"), dict)
    ):
        raise CoderToolError("Invalid Coder action binding.")
    operation = _operation(action["operation"])
    op = operation["op"]
    if not await audit.claim_effect(action):
        raise CoderToolError("Coder authorization unavailable or already consumed.")
    thread, action_id = action["thread_id"], action["action_id"]
    event = "coder_" + op
    await audit.record(thread, event, "invoked:" + action_digest(action), action_id)
    try:
        with _FILE_LOCK:
            root = Path(workspace_root).resolve(strict=True)
            path, before, data = _snapshot(root, operation)
            if before != action["precondition"]:
                raise CoderToolError("Project target changed after approval.")
            if op == "mkdir":
                if path.parent == root / "projects":
                    path.parent.mkdir(exist_ok=True)
                    _checked(root, operation["path"])
                path.mkdir()
                summary = "Project directory created."
            elif op == "read":
                assert data is not None
                data.decode("utf-8")
                summary = "Read bounded UTF-8 project text; inspect the artifact for content."
            elif op == "write":
                _write(path, operation["content"].encode("utf-8"), new=before["kind"] == "missing")
                summary = "Approved project file written."
            elif op == "delete":
                path.unlink()
                summary = "Approved project file deleted."
        if op in ("venv_info", "syntax_check"):
            project = root / "projects" / operation["path"].split("/")[1]
            summary = await _diagnostic(project, data if op == "syntax_check" else None)
    except asyncio.CancelledError:
        await audit.record(thread, event, "cancelled", action_id)
        raise
    except (OSError, RuntimeError, UnicodeError, WorkspacePathError, CoderToolError):
        await audit.record(thread, event, "failed", action_id)
        raise CoderToolError("Approved Coder operation failed safely.") from None
    await audit.record(thread, event, "completed", action_id)
    artifacts = []
    if op in {"read", "write", "syntax_check"}:
        artifacts.append({"type": "code", "rel_path": operation["path"], "description": summary})
    return {"summary": summary, "artifacts": artifacts, "error_context": ""}
