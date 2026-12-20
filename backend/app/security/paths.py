"""Workspace-relative path validation for POSIX input on Windows and Unix."""

from __future__ import annotations

from pathlib import Path, PureWindowsPath


class WorkspacePathError(ValueError):
    """An invalid workspace path; the message never echoes user input."""


_WINDOWS_INVALID = frozenset('<>:"|?*')


def _parts(relative_path: str) -> list[str]:
    if not isinstance(relative_path, str) or not relative_path:
        raise WorkspacePathError("A non-empty workspace-relative path is required")
    if relative_path.startswith("/") or "\\" in relative_path:
        raise WorkspacePathError("Only relative POSIX paths are accepted")

    # Reject drives, alternate data streams, invalid Windows names, and
    # control characters on every OS so artifacts remain portable.
    parts: list[str] = []
    for part in relative_path.split("/"):
        if part in ("", "."):
            continue
        if (
            part == ".."
            or part.endswith((" ", "."))
            or any(c in _WINDOWS_INVALID or ord(c) < 32 or ord(c) == 127 for c in part)
            or PureWindowsPath(part).is_reserved()
        ):
            raise WorkspacePathError("Invalid or non-portable path component")
        parts.append(part)
    if not parts:
        raise WorkspacePathError("A path to a workspace child is required")
    return parts


def resolve_workspace_path(
    workspace_root: str | Path,
    relative_path: str,
    *,
    require_exists: bool = False,
) -> Path:
    """Return an absolute canonical child path or raise WorkspacePathError.

    The configured workspace root is a trusted, existing directory. The input
    is a decoded, relative POSIX path. Repeated separators and '.' normalize;
    '\\', '..', drives, reserved Windows names and escapes do not.

    Existing symlinks are resolved at every prefix. Missing final paths are
    permitted for future creation unless require_exists=True. This is an input
    guard, not an atomic filesystem operation: callers must protect against
    races, hard links, and arbitrary processes (see docs/SECURITY.md).
    """
    parts = _parts(relative_path)
    try:
        root = Path(workspace_root).resolve(strict=True)
        if not root.is_dir():
            raise WorkspacePathError("Workspace root must be an existing directory")

        resolved = root
        for index, part in enumerate(parts):
            resolved = (resolved / part).resolve(strict=False)
            if resolved == root or not resolved.is_relative_to(root):
                raise WorkspacePathError("Path escapes or aliases the workspace root")
            if index < len(parts) - 1 and resolved.exists() and not resolved.is_dir():
                raise WorkspacePathError("A parent path is not a directory")

        if require_exists:
            resolved = resolved.resolve(strict=True)
            if resolved == root or not resolved.is_relative_to(root):
                raise WorkspacePathError("Path escapes or aliases the workspace root")
        return resolved
    except WorkspacePathError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        # Do not expose host paths through HTTP or tool-error messages.
        raise WorkspacePathError("Workspace path could not be resolved") from exc
