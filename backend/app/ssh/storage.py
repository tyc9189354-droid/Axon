"""Private SSH onboarding file verification and atomic writes."""
from __future__ import annotations

import os
from pathlib import Path
import stat
from uuid import uuid4

from app.ssh.profile import SSHSetupError

_MAX_FILE = 8192
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _safe_stat(path: Path, directory: bool = False) -> os.stat_result | None:
    try:
        result = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise SSHSetupError("SSH onboarding storage is inaccessible.") from None
    if (
        stat.S_ISLNK(result.st_mode)
        or getattr(result, "st_file_attributes", 0) & _REPARSE
        or (not stat.S_ISDIR(result.st_mode) if directory else
            not stat.S_ISREG(result.st_mode) or result.st_nlink != 1)
    ):
        raise SSHSetupError("SSH onboarding storage contains an unsafe file or link.")
    return result


def _verify_posix(info: os.stat_result, private: bool) -> None:
    if os.name != "nt":
        if info.st_uid != os.getuid() or (private and info.st_mode & 0o077):
            raise SSHSetupError("SSH onboarding storage must be owned and accessible only by this user.")


def _read(path: Path, *, private: bool = True) -> str | None:
    st = _safe_stat(path)
    if st is None:
        return None
    _verify_posix(st, private)
    if st.st_size > _MAX_FILE:
        raise SSHSetupError("SSH onboarding storage exceeds the size limit.")
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
                raise SSHSetupError("SSH onboarding storage changed during verification.")
            data = stream.read(_MAX_FILE + 1)
        if len(data) > _MAX_FILE:
            raise SSHSetupError("SSH onboarding storage exceeds the size limit.")
        return data.decode("utf-8")
    except (OSError, UnicodeError):
        raise SSHSetupError("SSH onboarding storage could not be read.") from None


def _write_new(path: Path, content: str) -> None:
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags, 0o600), "wb") as stream:
            stream.write(content.encode("utf-8"))
    except OSError:
        raise SSHSetupError("SSH onboarding storage could not be created.") from None


def _write_replace(root: Path, name: str, content: str) -> None:
    destination = root / name
    previous = _safe_stat(destination)
    if previous is not None:
        _verify_posix(previous, True)
    temporary = root / ("state-" + uuid4().hex)
    _write_new(temporary, content)
    try:
        _safe_stat(destination)
        temporary.replace(destination)
    except OSError:
        raise SSHSetupError("SSH onboarding settings could not be saved.") from None
    finally:
        temporary.unlink(missing_ok=True)
