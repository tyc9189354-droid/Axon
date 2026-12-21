"""Desktop-only, public Axon preview discovery; never downloads or executes code."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time

from fastapi import FastAPI, HTTPException, Request
from starlette.responses import JSONResponse
import httpx

from app.api.access import _require

API = "https://api.github.com/repos/tyc9189354-droid/Axon"
RELEASES = "https://github.com/tyc9189354-droid/Axon/releases"
SHA = re.compile(r"[0-9a-f]{40}")
TAG = re.compile(r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)-preview\.g([0-9a-f]{40})")
ASSETS = {"Axon-windows-x64.exe", "Axon-macos-arm64.dmg", "SHA256SUMS.txt"}
MAX_RESPONSE = 1024 * 1024


def candidate(item: object) -> tuple[str, str] | None:
    if not isinstance(item, dict) or item.get("draft") is not False or item.get("prerelease") is not True:
        return None
    tag = item.get("tag_name")
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not match or item.get("target_commitish") != match[1]:
        return None
    assets = item.get("assets")
    if not isinstance(assets, list) or len(assets) != len(ASSETS):
        return None
    names = set()
    for asset in assets:
        if not isinstance(asset, dict):
            return None
        name = asset.get("name")
        if not isinstance(name, str) or name not in ASSETS or asset.get("state") != "uploaded":
            return None
        if asset.get("browser_download_url") != f"{RELEASES}/download/{tag}/{name}":
            return None
        names.add(name)
    if names != ASSETS:
        return None
    return tag, match[1]


async def read_json(client: httpx.AsyncClient, suffix: str) -> object:
    async with client.stream("GET", API + suffix) as response:
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > MAX_RESPONSE:
                raise ValueError("Release metadata too large")
            body.extend(chunk)
        return json.loads(body)


async def discover(current: str, client: httpx.AsyncClient) -> str | None:
    items = await read_json(client, "/releases?per_page=10")
    if not isinstance(items, list):
        raise ValueError("Invalid release metadata")
    # GitHub publication order can differ from commit order; never offer an
    # older/parallel commit merely because its installer finished later.
    for item in items[:10]:
        match = candidate(item)
        if match is None:
            continue
        tag, sha = match
        if sha == current:
            continue
        relation = await read_json(client, f"/compare/{current}...{sha}?per_page=1&page=2")
        if (isinstance(relation, dict) and relation.get("status") == "ahead"
                and isinstance(relation.get("merge_base_commit"), dict)
                and relation["merge_base_commit"].get("sha") == current):
            return tag
    return None


class ReleaseDiscovery:
    def __init__(self, current: str | None):
        self.current = current if isinstance(current, str) and SHA.fullmatch(current) else None
        self.lock = asyncio.Lock()
        self.checked = -300.0
        self.result: dict = {"state": "disabled" if self.current is None else "unavailable", "tag": None}

    async def check(self) -> dict:
        if self.current is None:
            return self.result
        async with self.lock:
            if time.monotonic() - self.checked < 300:
                return self.result
            self.checked = time.monotonic()
            try:
                async with asyncio.timeout(20), httpx.AsyncClient(
                    follow_redirects=False, trust_env=False, timeout=8,
                    headers={"Accept": "application/vnd.github+json", "User-Agent": "Axon-release-check"},
                ) as client:
                    tag = await discover(self.current, client)
                self.result = {"state": "available" if tag else "current", "tag": tag}
            except (httpx.HTTPError, ValueError, TypeError, TimeoutError, RecursionError):
                self.result = {"state": "unavailable", "tag": None}
            return self.result

    async def open(self) -> None:
        async with self.lock:
            tag = self.result.get("tag")
            url = f"{RELEASES}/tag/{tag}" if self.result["state"] == "available" and isinstance(tag, str) and TAG.fullmatch(tag) else RELEASES
            if sys.platform == "win32":
                await asyncio.to_thread(os.startfile, url)
            elif sys.platform == "darwin":
                await asyncio.to_thread(subprocess.run, ["/usr/bin/open", url],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=5, check=True)
            else:
                raise OSError("Unsupported desktop platform")


def install_release_routes(app: FastAPI, current: str | None) -> None:
    manager = ReleaseDiscovery(current)

    @app.get("/api/releases/status")
    async def status(request: Request):
        _require(request)
        return JSONResponse(await manager.check(), headers={"Cache-Control": "no-store"})

    @app.post("/api/releases/open")
    async def open_release(request: Request):
        _require(request)
        # Opening a fixed official page is an explicit user action; no
        # request-controlled URL, path, shell arguments, or installer.
        if request.query_params or request.headers.get("content-length", "0") != "0":
            raise HTTPException(400, "Unexpected parameters.")
        try:
            await manager.open()
        except (OSError, AttributeError, subprocess.SubprocessError):
            raise HTTPException(409, "Open the Axon GitHub Releases page manually.") from None
        return {"ok": True}
