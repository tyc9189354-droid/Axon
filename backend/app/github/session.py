"""Fixed-origin GitHub REST and ephemeral device authorization session."""
from __future__ import annotations

import asyncio
import json
import re
import secrets
import time
from pathlib import Path

import httpx
from app.github.contracts import API, LOGIN, MAX_RESPONSE, OWNER, CLIENT, SyncError, matching


class GitHubSession:
    def __init__(self, root: Path, *, transport=None):
        self.root = root
        self.transport = transport
        self.lock = asyncio.Lock()
        self.token = None
        self.login = None
        self.session_id = None
        self.user_id = None
        self.expires = 0.0
        self.device = None
        self.plan = None

    async def request(self, method, base, endpoint, *, data=None, body=None, params=None, auth=False):
        if base not in (API, LOGIN) or not endpoint.startswith("/") or endpoint.startswith("//"):
            raise SyncError("Invalid service endpoint.")
        headers = {"Accept": "application/json" if base == LOGIN else "application/vnd.github+json"}
        if base == API:
            headers["X-GitHub-Api-Version"] = "2022-11-28"
        if auth:
            if not self.token or self.expires <= time.monotonic():
                self.disconnect()
                raise SyncError("Sign in to GitHub first.")
            headers["Authorization"] = "Bearer " + self.token
        try:
            async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=20,
                                         transport=self.transport) as client:
                async with client.stream(method, base + endpoint, headers=headers, data=data,
                                         json=body, params=params) as response:
                    if not 200 <= response.status_code < 300:
                        raise SyncError("GitHub rejected the request. Check repository access and branch protection.")
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(raw) + len(chunk) > MAX_RESPONSE:
                            raise SyncError("GitHub response exceeds limit.")
                        raw.extend(chunk)
                    return json.loads(raw) if raw else {}
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            if isinstance(exc, SyncError):
                raise
            raise SyncError("GitHub request failed.") from None

    def disconnect(self):
        self.token = self.login = self.device = self.plan = None
        self.expires = 0.0
        self.session_id = None
        self.user_id = None

    def status(self):
        if self.token and self.expires <= time.monotonic():
            self.disconnect()
        return {"connected": bool(self.token), "login": self.login}

    async def start(self, client_id):
        if not matching(client_id, CLIENT):
            raise SyncError("Enter the public GitHub App Client ID.")
        self.disconnect()
        result = await self.request("POST", LOGIN, "/login/device/code", data={"client_id": client_id})
        if not isinstance(result, dict) or result.get("verification_uri") != LOGIN + "/login/device":
            raise SyncError("Could not start GitHub device sign-in.")
        device, user = result.get("device_code"), result.get("user_code")
        if not isinstance(device, str) or not 1 <= len(device) <= 512 or not matching(user, re.compile(r"[A-Z0-9-]{4,24}")):
            raise SyncError("Invalid device authorization response.")
        interval = max(5, min(60, int(result.get("interval", 5))))
        lifetime = max(1, min(900, int(result.get("expires_in", 900))))
        self.device = [client_id, device, time.monotonic()+lifetime, time.monotonic()+interval, interval]
        return {"user_code": user, "verification_uri": LOGIN+"/login/device", "interval": interval}

    async def poll(self):
        d = self.device
        if not d or d[2] <= time.monotonic():
            self.device = None
            raise SyncError("Start a new GitHub sign-in.")
        if time.monotonic() < d[3]:
            return {"pending": True, "interval": d[4]}
        d[3] = time.monotonic()+d[4]
        result = await self.request("POST", LOGIN, "/login/oauth/access_token", data={
            "client_id": d[0], "device_code": d[1],
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        error = result.get("error")
        if error in ("authorization_pending", "slow_down"):
            if error == "slow_down":
                d[4] += 5
                d[3] = time.monotonic()+d[4]
            return {"pending": True, "interval": d[4]}
        self.device = None
        token = result.get("access_token")
        # Accept only GitHub App user access tokens, not broad OAuth/PAT tokens.
        if error or not isinstance(token, str) or not token.startswith("ghu_") or len(token) > 512:
            raise SyncError("GitHub App authorization failed.")
        self.token = token
        self.expires = time.monotonic()+min(8*3600, max(1, int(result.get("expires_in", 8*3600))))
        try:
            user = await self.request("GET", API, "/user", auth=True)
            if not matching(user.get("login"), OWNER):
                raise SyncError("Invalid GitHub account.")
            self.login = user["login"]
            if type(user.get("id")) is int and 0 < user["id"] < 2**63:
                self.user_id = user["id"]
            self.session_id = secrets.token_urlsafe(24)
        except Exception:
            self.disconnect()
            raise
        return self.status()
