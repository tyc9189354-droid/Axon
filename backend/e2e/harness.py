"""Isolated production FastAPI server; only provider responses are mocked."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import asyncio
import json
from pathlib import Path
import secrets
import socket
import threading
import time

import uvicorn

from app.main import create_app
from app.models.router import MockLLM

ORIGIN = "http://localhost:1420"
DIST = Path(__file__).resolve().parents[2] / "dist"


def route(name="finish", *, answer="Completed offline"):
    return json.dumps({"route": name, "task": "" if name == "finish" else "Propose a test file",
                       "answer": answer if name == "finish" else ""})


def write_proposal(path, content):
    return json.dumps({"op": "write", "path": path, "content": content})


class BlockingMock(MockLLM):
    def __init__(self):
        super().__init__(route())
        self.entered = threading.Event()
        self.cancelled = threading.Event()

    async def complete(self, messages):
        self.entered.set()
        try:
            await asyncio.sleep(120)
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return await super().complete(messages)


@dataclass
class Backend:
    base: str
    token: str = field(repr=False)
    workspace: Path


@contextmanager
def live_backend(tmp_path, router):
    workspace = tmp_path / "workspace"
    (workspace / "projects/demo").mkdir(parents=True)
    token = secrets.token_urlsafe(32)
    app = create_app(router=router, workspace_root=workspace, session_token=token)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, lifespan="on"))
    worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            if not worker.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("Isolated backend did not start")
            time.sleep(0.02)
        yield Backend(f"http://127.0.0.1:{listener.getsockname()[1]}", token, workspace)
    finally:
        server.should_exit = True
        worker.join(15)
        listener.close()
        if worker.is_alive():
            server.force_exit = True
            raise RuntimeError("Isolated backend did not stop")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


@contextmanager
def frontend_server():
    if not (DIST / "index.html").is_file():
        raise RuntimeError("Build the production frontend with npm run build before browser E2E")
    server = ThreadingHTTPServer(("127.0.0.1", 1420), partial(QuietHandler, directory=str(DIST)))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield ORIGIN
    finally:
        server.shutdown()
        server.server_close()
        worker.join(5)
