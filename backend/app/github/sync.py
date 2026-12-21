"""Bounded GitHub REST sync; device token and approval snapshots stay in memory."""
from __future__ import annotations
import base64
import hashlib
import secrets
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote


from app.security.paths import resolve_workspace_path, WorkspacePathError
from app.github.session import GitHubSession
from app.github.contracts import (API, LOGIN, MAX_FILE, MAX_FILES, MAX_TOTAL, MAX_RESPONSE,
                                  SHA, OWNER, REPO, CLIENT, BRANCH, SyncError, matching,
                                  repo_name, branch_name, safe_path, digest)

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


class GitHubSync(GitHubSession):
    """Selected-file transfer on an authenticated desktop session."""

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
