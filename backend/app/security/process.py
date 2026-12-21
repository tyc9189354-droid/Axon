"""Fixed trusted subprocesses and Windows job containment; not a model-facing tool."""
from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
import os
from pathlib import Path
import signal
import subprocess

from app.tools.errors import CoderToolError

MAX_OUTPUT_BYTES = 8 * 1024
MAX_ERROR_CONTEXT = 2000
TIMEOUT_SECONDS = 60


# The child waits for one byte before running any trusted program. On Windows
# this gives the parent time to attach it to a kill-on-close Job Object;
# POSIX uses a new session/process group. Neither accepts user-provided code.
_BOOTSTRAP = """
import sys
if sys.stdin.buffer.read(1) != b'1':
    raise SystemExit(125)
source = sys.argv.pop(1)
exec(compile(source, '<axon-trusted-program>', 'exec'), {'__name__': '__main__'})
"""


class _WindowsJob:
    """Private Windows Job Object, with atomic whole-tree kill on close."""

    def __init__(self, process: subprocess.Popen):
        import ctypes
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
            )]

        class BASIC_LIMIT(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class EXTENDED_LIMIT(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BASIC_LIMIT), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        self._close = kernel.CloseHandle
        self._handle = kernel.CreateJobObjectW(None, None)
        if not self._handle:
            raise CoderToolError("Windows process containment could not be initialized.")
        limits = EXTENDED_LIMIT()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if (
            not kernel.SetInformationJobObject(self._handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            or not kernel.AssignProcessToJobObject(self._handle, int(process._handle))
        ):
            self.close()
            raise CoderToolError("Windows process containment could not be initialized.")

    def close(self) -> None:
        if self._handle:
            self._close(self._handle)
            self._handle = None


@dataclass(frozen=True)
class _ProcessResult:
    returncode: int
    stdout: str
    stderr: str


def _drain(stream, limit: int) -> bytes:
    result = bytearray()
    with stream:
        while chunk := stream.read(4096):
            result.extend(chunk)
            if len(result) > limit:
                del result[:-limit]
    return bytes(result)


async def _run_trusted_python(
    interpreter: Path, script: str, args: list[str], *, cwd: Path,
    timeout: float = TIMEOUT_SECONDS,
) -> _ProcessResult:
    """Internal-only trusted fixed-program launcher; not a model-facing tool."""
    if not (0 < timeout <= TIMEOUT_SECONDS):
        raise CoderToolError("Invalid process timeout.")
    # No API keys, tokens, Python path, proxy or ambient app credentials.
    environment = {"PYTHONUTF8": "1"}
    for key in ("SystemRoot", "WINDIR", "TEMP", "TMP", "TMPDIR"):
        if key in os.environ:
            environment[key] = os.environ[key]
    process = subprocess.Popen(
        [str(interpreter), "-I", "-S", "-X", "utf8", "-c", _BOOTSTRAP, script, *args],
        cwd=cwd, env=environment, shell=False,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}),
    )
    job = None
    tasks = []
    try:
        if os.name == "nt":
            job = _WindowsJob(process)
        assert process.stdin is not None
        process.stdin.write(b"1")
        process.stdin.flush()
        process.stdin.close()
        assert process.stdout is not None and process.stderr is not None
        tasks = [
            asyncio.create_task(asyncio.to_thread(_drain, process.stdout, MAX_OUTPUT_BYTES)),
            asyncio.create_task(asyncio.to_thread(_drain, process.stderr, MAX_ERROR_CONTEXT * 4)),
            asyncio.create_task(asyncio.to_thread(process.wait)),
        ]
        try:
            # Do not cancel pipe drain tasks: they must finish after tree kill.
            stdout, stderr, returncode = await asyncio.wait_for(asyncio.shield(asyncio.gather(*tasks)), timeout)
        except TimeoutError:
            raise CoderToolError("Trusted Python diagnostic timed out.") from None
        return _ProcessResult(returncode, stdout.decode("utf-8", errors="replace"),
                              stderr.decode("utf-8", errors="replace")[-MAX_ERROR_CONTEXT:])
    finally:
        # Clean descendants even when the direct child exits successfully.
        if job is not None:
            job.close()
        elif os.name != "nt":
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        if process.poll() is None:
            with suppress(OSError):
                process.kill()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        else:
            await asyncio.to_thread(process.wait)
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
