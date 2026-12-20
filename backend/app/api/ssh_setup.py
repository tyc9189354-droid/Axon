"""Desktop-only, authenticated SSH onboarding; no model-facing tools."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.responses import JSONResponse
from typing import Literal

from app.api.transport import _require

Action = Literal["initialize", "enable_github", "test_github", "save_remote",
                 "test_remote", "finish", "open_github", "open_server_settings"]

class SetupAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Action
    host: str | None = Field(default=None, max_length=253)
    user: str | None = Field(default=None, max_length=64)
    port: int | None = Field(default=None, ge=1, le=65535)
    host_key: str | None = Field(default=None, max_length=512)
    fingerprint: str | None = Field(default=None, max_length=128)

def desktop_ssh_root() -> Path:
    # Service-owned location, never derived from model/renderer/workspace input.
    home = Path.home()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
        if not base.is_absolute():
            raise ValueError("Invalid app data directory")
        return base / "Axon" / "ssh"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Axon" / "ssh"
    return home / ".local" / "share" / "Axon" / "ssh"

async def _open_settings(action: str) -> dict:
    # No URL, command, arguments or elevation supplied from the renderer.
    # The OS/user controls installation, authorized accounts and firewall.
    github = action == "open_github"
    if sys.platform == "win32":
        uri = "https://github.com/settings/keys" if github else "ms-settings:optionalfeatures"
        try:
            await asyncio.to_thread(os.startfile, uri)
            return {"ok": True, "message": "Opened GitHub key settings." if github else "Opened Windows Optional Features. Use Services to start OpenSSH only after configuring restricted access."}
        except (OSError, AttributeError):
            pass
    elif sys.platform == "darwin":
        uri = "https://github.com/settings/keys" if github else "x-apple.systempreferences:com.apple.Sharing-Settings.extension"
        try:
            result = await asyncio.to_thread(subprocess.run, ["/usr/bin/open", uri],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, check=False)
            if result.returncode == 0:
                return {"ok": True, "message": "Opened GitHub key settings." if github else "Opened System Settings. Select General > Sharing > Remote Login."}
        except (OSError, subprocess.SubprocessError):
            pass
    return {"ok": False, "message": "Open the listed settings manually. No system changes were made."}

def install_ssh_routes(app: FastAPI, root: Path) -> None:
    # Import only when the trusted desktop entry point explicitly enables it.
    from app.ssh import SSHSetup, SSHSetupError
    manager = SSHSetup(root)

    def reply(data):
        return JSONResponse(data, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/api/ssh/status")
    async def status(request: Request):
        _require(request)
        try:
            return reply(await manager.status())
        except (SSHSetupError, OSError, ValueError):
            raise HTTPException(409, "SSH setup unavailable. Check the local OpenSSH client and private Axon data directory.") from None

    @app.post("/api/ssh/action")
    async def action(request: Request):
        _require(request)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise HTTPException(415, "JSON is required.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 4096:
                raise HTTPException(413, "SSH setup request exceeds size limit.")
            body.extend(chunk)
        try:
            def unique_pairs(pairs):
                result = {}
                for k, v in pairs:
                    if k in result:
                        raise ValueError("Duplicate field")
                    result[k] = v
                return result
            payload = SetupAction.model_validate(json.loads(body, object_pairs_hook=unique_pairs))
            expected = {"action", "host", "user", "port", "host_key", "fingerprint"} if payload.action == "save_remote" else {"action"}
            if payload.model_fields_set != expected or (payload.action == "save_remote" and any(getattr(payload,k) is None for k in expected - {"action"})):
                raise ValueError("Unexpected action fields")
        except (ValidationError, ValueError, UnicodeError, RecursionError):
            raise HTTPException(400, "Invalid SSH setup action.") from None
        # These operations are never exposed through graph, skills or shell tools.
        audit = request.app.state.ssh_audit
        try:
            await audit.record("ssh-setup", "ssh_" + payload.action, "requested")
            if payload.action == "save_remote":
                result = await manager.save_remote(payload.host, payload.user, payload.port, payload.host_key, payload.fingerprint)
            elif payload.action in ("open_github", "open_server_settings"):
                result = await _open_settings(payload.action)
            else:
                operation = {
                    "initialize": manager.initialize, "enable_github": manager.enable_github,
                    "test_github": manager.test_github, "test_remote": manager.test_remote,
                    "finish": manager.finish,
                }[payload.action]
                result = await operation()
            await audit.record("ssh-setup", "ssh_" + payload.action, "completed" if result.get("ok", True) else "failed")
            return reply(result)
        except (SSHSetupError, OSError, ValueError):
            await audit.record("ssh-setup", "ssh_" + payload.action, "failed")
            raise HTTPException(409, "SSH setup action failed. Check the inputs, key permissions and OpenSSH availability.") from None
