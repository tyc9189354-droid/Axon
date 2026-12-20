"""Authenticated desktop-only GitHub file synchronization routes."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import os
import subprocess
import sys
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.responses import JSONResponse

from app.api.transport import _require
from app.github.sync import GitHubSync, SyncError
from app.security.paths import WorkspacePathError


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["status", "start", "poll", "open_device", "disconnect", "list",
                    "prepare", "apply", "discard"]
    client_id: str | None = Field(default=None, max_length=128)
    owner: str | None = Field(default=None, max_length=39)
    repository: str | None = Field(default=None, max_length=100)
    branch: str | None = Field(default=None, max_length=128)
    direction: Literal["pull", "push"] | None = None
    paths: list[str] | None = Field(default=None, max_length=20)
    message: str | None = Field(default=None, max_length=200)
    approval: str | None = Field(default=None, max_length=64)


async def open_device():
    url = "https://github.com/login/device"
    if sys.platform == "win32":
        await asyncio.to_thread(os.startfile, url)
    elif sys.platform == "darwin":
        result = await asyncio.to_thread(subprocess.run, ["/usr/bin/open", url],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5, check=False)
        if result.returncode:
            raise SyncError("Open github.com/login/device manually.")
    else:
        raise SyncError("Open github.com/login/device manually.")
    return {"ok": True}


def install_github_routes(app: FastAPI, root: Path) -> None:
    manager = GitHubSync(root)
    app.state.github_sync = manager

    @app.post("/api/github/action")
    async def action(request: Request):
        _require(request)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise HTTPException(415, "JSON is required.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body)+len(chunk) > 16384:
                raise HTTPException(413, "Request too large.")
            body.extend(chunk)
        try:
            def unique(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError()
                    result[key] = value
                return result
            p = Action.model_validate(json.loads(body, object_pairs_hook=unique))
            fields = {
                "start": {"client_id"}, "list": {"owner", "repository", "branch"},
                "prepare": {"owner", "repository", "branch", "direction", "paths", "message"},
                "apply": {"approval"},
            }.get(p.action, set())
            if p.model_fields_set != fields | {"action"} or any(getattr(p, f) is None for f in fields):
                raise ValueError()
        except (ValidationError, ValueError, UnicodeError, RecursionError):
            raise HTTPException(400, "Invalid GitHub request.") from None

        audit = request.app.state.ssh_audit
        async with manager.lock:
            try:
                await audit.record("github-sync", "github_"+p.action, "requested")
                async with asyncio.timeout(85):
                    if p.action == "start":
                        result = await manager.start(p.client_id)
                    elif p.action == "poll":
                        result = await manager.poll()
                    elif p.action == "open_device":
                        if manager.device is None:
                            raise SyncError("Start sign in first.")
                        result = await open_device()
                    elif p.action == "disconnect":
                        manager.disconnect()
                        result = manager.status()
                    elif p.action == "list":
                        result = await manager.list_files(p.owner,p.repository,p.branch)
                    elif p.action == "prepare":
                        result = await manager.prepare(p.direction,p.owner,p.repository,p.branch,p.paths,p.message)
                    elif p.action == "apply":
                        result = await manager.apply(p.approval)
                    elif p.action == "discard":
                        manager.plan = None
                        result = {"ok": True}
                    else:
                        result = manager.status()
                await audit.record("github-sync", "github_"+p.action, "completed")
                return JSONResponse(result, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
            except (SyncError, WorkspacePathError, OSError, ValueError, TypeError, KeyError, AttributeError, TimeoutError, subprocess.SubprocessError) as exc:
                await audit.record("github-sync", "github_"+p.action, "failed")
                # Only controlled SyncError messages reach UI. Raw response,
                # local paths, tokens and exception chains never reach renderer.
                message = str(exc) if isinstance(exc, SyncError) else "GitHub action failed. Check repository and local files."
                raise HTTPException(409, message) from None
