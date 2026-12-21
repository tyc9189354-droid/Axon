"""Desktop-only provider configuration and explicit fixed-loopback discovery."""
from __future__ import annotations

import asyncio
import json

from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError
from starlette.responses import JSONResponse

from app.api.access import _require
from app.settings.models import ModelSettingsForm, ModelSettingsManager, unique_pairs
from app.settings.vault import VaultUnavailable

# The service name is only a candidate associated with a conventional port.
# A successful TCP connect does not authenticate the service or its protocol.
_CANDIDATES = (("ollama", 11434), ("lmstudio", 1234), ("llama", 8080))


async def detect_local_services() -> dict:
    async def probe(name: str, port: int):
        reachable = False
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 0.7)
            reachable = True
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 0.2)
            except (OSError, TimeoutError):
                pass
        except (OSError, TimeoutError):
            pass
        return {"id": name, "base_url": f"http://127.0.0.1:{port}/v1", "reachable": reachable}

    return {"services": await asyncio.gather(*(probe(name, port) for name, port in _CANDIDATES))}


async def _json_body(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON is required.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise HTTPException(413, "Model settings request exceeds size limit.")
        body.extend(chunk)
    try:
        return json.loads(body, object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(400, "Invalid model settings request.") from None


def install_model_settings_routes(app: FastAPI, manager: ModelSettingsManager) -> None:
    def reply(data):
        return JSONResponse(data, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/api/models/settings")
    async def status(request: Request):
        _require(request)
        try:
            return reply(manager.status())
        except VaultUnavailable:
            raise HTTPException(503, "Model settings are unavailable.") from None

    @app.post("/api/models/settings")
    async def save(request: Request):
        _require(request)
        try:
            form = ModelSettingsForm.model_validate(await _json_body(request))
        except ValidationError:
            raise HTTPException(400, "Invalid model settings.") from None
        audit = request.app.state.model_settings_audit
        await audit.record("model-settings", "model_settings_save", "requested")
        try:
            result = await manager.save(form)
        except VaultUnavailable:
            await audit.record("model-settings", "model_settings_save", "failed")
            raise HTTPException(503, "OS credential storage is unavailable.") from None
        except (ValidationError, ValueError):
            await audit.record("model-settings", "model_settings_save", "failed")
            raise HTTPException(400, "Invalid model settings.") from None
        await audit.record("model-settings", "model_settings_save", "completed")
        return reply(result)

    @app.post("/api/models/detect")
    async def detect(request: Request):
        _require(request)
        if await _json_body(request) != {}:
            raise HTTPException(400, "Local discovery accepts an empty object only.")
        audit = request.app.state.model_settings_audit
        await audit.record("model-settings", "model_settings_detect", "requested")
        result = await detect_local_services()
        await audit.record("model-settings", "model_settings_detect", "completed")
        return reply(result)
