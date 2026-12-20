"""Bounded GitHub REST sync; device token and approval snapshots stay in memory."""
from __future__ import annotations
import asyncio
import base64
import hashlib
import json
import re
import secrets
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx

from app.security.paths import resolve_workspace_path, WorkspacePathError

API = "https://api.github.com"
LOGIN = "https://github.com"
MAX_FILE = 1024 * 1024
MAX_FILES = 20
MAX_TOTAL = 5 * MAX_FILE
MAX_RESPONSE = 8 * MAX_FILE
SHA = re.compile(r"[0-9a-f]{40}")
OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}")
CLIENT = re.compile(r"[A-Za-z0-9_.-]{8,128}")
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")


class SyncError(ValueError):
    pass


def matching(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def repo_name(owner, repo):
    if not matching(owner, OWNER) or not matching(repo, REPO) or repo in {".", ".."}:
        raise SyncError("Invalid GitHub repository.")
    return f"{owner}/{repo}"


def branch_name(branch):
    if not matching(branch, BRANCH) or ".." in branch or any(
            p in {"", ".", ".."} or p.startswith(".") or p.endswith((".", ".lock"))
            for p in branch.split("/")):
        raise SyncError("Invalid GitHub branch.")
    return branch


def safe_path(path):
    if not isinstance(path, str) or len(path) > 240 or any(p in {"", ".", ".."} for p in path.split("/")):
        raise SyncError("Invalid repository file path.")
    # Portable, non-linked workspace paths. Deliberately exclude control and
    # credential directories from both pull and push to reduce accidental leaks.
    lowered = [p.casefold() for p in path.split("/")]
    if any(p in {".git", ".ssh", ".venv", "node_modules", ".axon-signing", "__pycache__",
                 ".npmrc", ".pypirc", ".netrc", "id_ed25519", "id_rsa"}
           or p.startswith(".env") or p.endswith((".pem", ".key", ".p12", ".pfx", ".p8"))
           for p in lowered):
        raise SyncError("Credential or internal path is not supported.")
    return path


def digest(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


@dataclass
class Plan:
    id: str
    direction: str
    repo: str
    branch: str
    head: str
    tree: str
    files: list
    message: str
    expires: float


class GitHubSync:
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

    async def head(self, repo, branch):
        prefix = "/repos/" + repo
        ref = await self.request("GET", API, prefix+"/git/ref/heads/"+quote(branch, safe="/"), auth=True)
        sha = ref.get("object", {}).get("sha")
        if ref.get("ref") != "refs/heads/"+branch or not matching(sha, SHA):
            raise SyncError("Branch is unavailable.")
        commit = await self.request("GET", API, prefix+"/git/commits/"+sha, auth=True)
        tree = commit.get("tree", {}).get("sha")
        if not matching(tree, SHA):
            raise SyncError("Could not resolve repository tree.")
        return sha, tree

    async def tree(self, repo, tree):
        result = await self.request("GET", API, "/repos/"+repo+"/git/trees/"+tree,
                                    params={"recursive": "1"}, auth=True)
        if result.get("truncated") or not isinstance(result.get("tree"), list):
            raise SyncError("Repository tree exceeds supported limit.")
        return {item["path"]: item for item in result["tree"] if isinstance(item, dict) and isinstance(item.get("path"), str)}

    async def list_files(self, owner, repo, branch):
        name, branch = repo_name(owner, repo), branch_name(branch)
        head, tree = await self.head(name, branch)
        entries = await self.tree(name, tree)
        files = []
        for path, entry in sorted(entries.items()):
            if entry.get("type") != "blob" or entry.get("mode") not in ("100644", "100755") or not isinstance(entry.get("size"), int) or not 0 <= entry["size"] <= MAX_FILE:
                continue
            try:
                self.local(name, path)
            except (ValueError, OSError):
                continue
            files.append(path)
            if len(files) >= 2000:
                break
        return {"files": files, "head": head, "workspace": "projects/github/"+name.lower()}

    def local(self, repo, path):
        path = safe_path(path)
        rel = "projects/github/"+repo.lower()+"/"+path
        target = resolve_workspace_path(self.root, rel)
        # Reject every symlink/junction, even links that resolve within workspace.
        current = self.root
        for component in rel.split("/"):
            current = current / component
            if current.is_symlink() or current.is_junction():
                raise SyncError("Linked workspace path rejected.")
        if target != current:
            raise SyncError("Workspace alias rejected.")
        return target

    def read(self, path):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE:
            raise SyncError("Unsupported local file.")
        data = path.read_bytes()
        if len(data) > MAX_FILE:
            raise SyncError("Local file exceeds size limit.")
        return data

    async def prepare(self, direction, owner, repository, branch, paths, message=""):
        self.plan = None
        repo, branch = repo_name(owner, repository), branch_name(branch)
        if direction not in ("pull", "push") or not 1 <= len(paths) <= MAX_FILES or len({p.casefold() for p in paths}) != len(paths):
            raise SyncError("Select between 1 and 20 unique files.")
        if direction == "push" and (not message.strip() or len(message) > 200):
            raise SyncError("Enter a commit message.")
        head, tree = await self.head(repo, branch)
        entries = await self.tree(repo, tree)
        files, total = [], 0
        for path in paths:
            local = self.local(repo, path)
            old = self.read(local)
            entry = entries.get(path)
            # Never edit symlinks/submodules or replace directories. Reject
            # case-insensitive aliases rather than silently creating duplicates.
            if any(p.casefold() == path.casefold() and p != path for p in entries):
                raise SyncError("Case-conflicting remote path.")
            for i in range(1,len(path.split("/"))):
                parent = "/".join(path.split("/")[:i])
                if parent in entries and entries[parent].get("type") != "tree":
                    raise SyncError("Remote parent path is not a directory.")
            if entry is not None and (entry.get("type") != "blob" or entry.get("mode") not in ("100644", "100755")):
                raise SyncError("Only normal repository files are supported.")
            if direction == "pull":
                if entry is None or not matching(entry.get("sha"), SHA) or not isinstance(entry.get("size"), int) or not 0 <= entry["size"] <= MAX_FILE:
                    raise SyncError("Remote file unavailable or too large.")
                response = await self.request("GET", API, "/repos/"+repo+"/git/blobs/"+entry["sha"], auth=True)
                if response.get("encoding") != "base64":
                    raise SyncError("Unsupported remote blob.")
                new = base64.b64decode("".join(response["content"].split()), validate=True)
                git_hash = hashlib.sha1(b"blob "+str(len(new)).encode()+b"\0"+new, usedforsecurity=False).hexdigest()
                if len(new) != entry["size"] or git_hash != entry["sha"]:
                    raise SyncError("Remote blob integrity failed.")
            else:
                if path.casefold().startswith(".github/workflows/"):
                    raise SyncError("Workflow files cannot be uploaded by this integration.")
                if old is None:
                    raise SyncError("Local file unavailable.")
                new = old
            total += len(new)
            if total > MAX_TOTAL:
                raise SyncError("Transfer exceeds 5 MiB.")
            files.append((path, digest(old), new, entry.get("mode", "100644") if entry else "100644",
                          entry.get("sha") if entry else None))
        self.plan = Plan(secrets.token_urlsafe(24), direction, repo, branch, head, tree, files,
                         message.strip(), time.monotonic()+300)
        return {"id": self.plan.id, "direction": direction, "repository": repo, "branch": branch, "head": head,
                "message": self.plan.message, "files": [{"path": p, "bytes": len(data),
                    "sha256": digest(data), "change": ("overwrite" if initial and digest(data) != initial else "unchanged" if initial else "new")
                    if direction == "pull" else ("replace" if remote else "new")}
                    for p, initial, data, _, remote in files]}

    async def apply(self, approval):
        plan, self.plan = self.plan, None
        if not plan or plan.id != approval or plan.expires < time.monotonic():
            raise SyncError("Approval expired; prepare the transfer again.")
        head, _ = await self.head(plan.repo, plan.branch)
        if head != plan.head:
            raise SyncError("Remote branch advanced; prepare again.")
        for path, before, _, _, _ in plan.files:
            if digest(self.read(self.local(plan.repo, path))) != before:
                raise SyncError("Local file changed; prepare again.")
        if plan.direction == "pull":
            # Per-file atomic replacement, no automatic deletion. Existing local
            # changes are only overwritten after the exact explicit approval.
            import os
            import tempfile
            for path, before, data, _, _ in plan.files:
                target = self.local(plan.repo, path)
                if digest(data) == before:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target = self.local(plan.repo, path)
                if digest(self.read(target)) != before:
                    raise SyncError("Local file changed; prepare again.")
                fd, temp = tempfile.mkstemp(prefix=".axon-pull-", dir=target.parent)
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(data)
                    os.replace(temp, target)
                finally:
                    Path(temp).unlink(missing_ok=True)
            return {"ok": True, "workspace": "projects/github/"+plan.repo.lower(), "head": head}
        prefix = "/repos/" + plan.repo
        elements = []
        for path, _, data, mode, _ in plan.files:
            blob = await self.request("POST", API, prefix+"/git/blobs", body={
                "content": base64.b64encode(data).decode("ascii"), "encoding": "base64"}, auth=True)
            sha = blob.get("sha")
            if not matching(sha, SHA) or sha != hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data, usedforsecurity=False).hexdigest():
                raise SyncError("Invalid GitHub blob result.")
            elements.append({"path": path, "mode": mode, "type": "blob", "sha": sha})
        tree = await self.request("POST", API, prefix+"/git/trees",
                                  body={"base_tree": plan.tree, "tree": elements}, auth=True)
        if not matching(tree.get("sha"), SHA):
            raise SyncError("Invalid GitHub tree result.")
        commit = await self.request("POST", API, prefix+"/git/commits", body={
            "message": plan.message, "tree": tree["sha"], "parents": [head]}, auth=True)
        sha = commit.get("sha")
        if not matching(sha, SHA):
            raise SyncError("Invalid GitHub commit result.")
        current, _ = await self.head(plan.repo, plan.branch)
        if current != head:
            raise SyncError("Remote branch advanced; no update was applied.")
        result = await self.request("PATCH", API, prefix+"/git/refs/heads/"+quote(plan.branch, safe="/"),
                                    body={"sha": sha, "force": False}, auth=True)
        if result.get("object", {}).get("sha") != sha:
            raise SyncError("GitHub commit result uncertain; inspect repository before retry.")
        return {"ok": True, "commit": sha}
