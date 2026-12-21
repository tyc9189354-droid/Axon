"""Trusted desktop launcher: bind loopback atomically, publish readiness, stop on stdin EOF.

The native parent owns the pipe and SESSION_TOKEN; the stdout protocol contains
only the port, never credentials. Running this module requires the already
synchronized Python environment and a session token. No provider is simulated.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import sys
import threading
from pathlib import Path

import uvicorn

from app.main import create_app
from app.api.ssh_setup import desktop_ssh_root
from app.security import verify_session_token
from app.settings.models import ModelSettingsManager
from app.settings.vault import native_vault

_GRACE_SECONDS = 8


async def serve() -> int:
    token = os.environ.get("SESSION_TOKEN")
    if not verify_session_token(token, token):
        return 2

    # The kernel reserves the port in the actual serving socket, avoiding a
    # release/rebind race between the Rust launcher and Python.
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    listener.setblocking(False)
    port = listener.getsockname()[1]
    # The native packaged launcher owns this fixed per-user directory.
    # Developer checkout launches retain their existing workspace behavior.
    data_dir = os.environ.get("AXON_DESKTOP_DATA_DIR")
    if data_dir is not None and not Path(data_dir).is_absolute():
        listener.close()
        return 2
    data = Path(data_dir) if data_dir else None
    # Trusted installer/test harnesses can suppress any access to the actual
    # user credential vault; this flag disables (never relaxes) model settings.
    model_settings = None if os.environ.get("AXON_DISABLE_MODEL_SETTINGS") == "1" else ModelSettingsManager(native_vault())
    app = create_app(session_token=token, ssh_setup_root=desktop_ssh_root(),
                     model_settings=model_settings,
                     **({"workspace_root": data / "workspace"} if data is not None else {}))
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        access_log=False,
        log_level="critical",
        lifespan="on",
        timeout_graceful_shutdown=_GRACE_SECONDS,
        ws_max_size=64 * 1024,
    )
    server = uvicorn.Server(config)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()

    def watch_parent() -> None:
        # Blocking I/O occurs on a daemon thread, not the event loop/default
        # executor. Only EOF has semantics; input bytes never become commands.
        try:
            while os.read(sys.stdin.fileno(), 256):
                pass
        except (OSError, ValueError):
            pass
        try:
            loop.call_soon_threadsafe(stop.set)
        except RuntimeError:
            pass

    threading.Thread(target=watch_parent, name="axon-parent-pipe", daemon=True).start()
    runner = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        while not server.started and not runner.done() and not stop.is_set():
            await asyncio.sleep(0.02)
        if not server.started or stop.is_set():
            server.should_exit = True
            await runner
            return 2
        # Native supervisor reads this bounded single-line protocol only.
        print(json.dumps({"port": port}, separators=(",", ":")), flush=True)
        stop_task = asyncio.create_task(stop.wait())
        try:
            done, _ = await asyncio.wait((runner, stop_task), return_when=asyncio.FIRST_COMPLETED)
            if stop_task in done:
                server.should_exit = True
            await runner
        finally:
            stop_task.cancel()
            await asyncio.gather(stop_task, return_exceptions=True)
        return 0 if server.started else 2
    finally:
        listener.close()
        if not runner.done():
            server.should_exit = True
            await runner


def main() -> int:
    # Do not echo model errors, environment values, URLs or tokens to the
    # desktop host. A failed startup is exposed as a generic exit status.
    logging.disable(logging.CRITICAL)
    try:
        return asyncio.run(serve())
    except (Exception, KeyboardInterrupt):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
