"""Managed full-history Git worktrees. Never execute repository scripts or hooks."""
from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
import hashlib
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import sys

from app.github.contracts import SyncError, branch_name, safe_path
from app.security.paths import resolve_workspace_path
from app.security.process import _WindowsJob, _BOOTSTRAP

LIMIT = 2 * 1024 * 1024
FILE_LIMIT = 64 * 1024 * 1024
TOTAL_LIMIT = 512 * 1024 * 1024


def _read(stream):
    result = bytearray()
    overflow = False
    with stream:
        while chunk := stream.read(65536):
            if len(result) + len(chunk) > LIMIT:
                overflow = True
            elif not overflow:
                result.extend(chunk)
    return bytes(result), overflow


def _linked(path):
    return path.is_symlink() or path.is_junction()


def _path(root, rel):
    result = resolve_workspace_path(root, rel)
    current = root
    for part in rel.split("/"):
        current /= part
        if _linked(current):
            raise SyncError("Linked Git workspace path rejected.")
    if result != current:
        raise SyncError("Aliased Git workspace path rejected.")
    return result


def _portable(path):
    from app.security.paths import _parts
    if not path or len(path) > 512 or "/".join(_parts(path)) != path or any(
        p.casefold() == ".git" or p.casefold().startswith("git~") for p in path.split("/")
    ):
        raise SyncError("Unsupported Git tree path.")


def upload_path(path):
    _portable(path)
    safe_path(path)
    if path.casefold().startswith(".github/workflows/"):
        raise SyncError("Workflow changes require a separate privileged workflow.")
    return path


class Worktree:
    def __init__(self, root, repo, *, remote=None):
        self.root = root.resolve()
        self.repo = repo
        self.rel = "projects/git/" + repo.lower()
        self.path = _path(self.root, self.rel)
        # Local remote override exists only for trusted offline integration tests.
        self.remote = remote or "https://github.com/" + repo + ".git"
        self.test_remote = remote is not None
        self.author = "Axon"
        self.email = "axon@users.noreply.github.com"
        executable = shutil.which("git")
        if not executable:
            raise SyncError("Git not installed. Install Git for Windows or macOS Git, then restart Axon.")
        self.git = Path(executable).resolve()
        if self.git.is_relative_to(self.root):
            raise SyncError("Untrusted Git executable.")

    async def run(self, *args, token=None, cwd=None, allowed=(0,)):
        # No inherited Git configuration, credentials, proxies, external tools,
        # custom hooks or user-supplied flags. GitHub token exists only in child env.
        env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP", "TMPDIR", "PATH") if key in os.environ}
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH","").split(os.pathsep)
                                     if Path(p).is_absolute() and not Path(p).resolve().is_relative_to(self.root))
        env.update({"GIT_CONFIG_NOSYSTEM":"1", "GIT_CONFIG_GLOBAL":os.devnull,
                    "GIT_TERMINAL_PROMPT":"0", "GCM_INTERACTIVE":"Never", "GIT_OPTIONAL_LOCKS":"0",
                    "GIT_NO_REPLACE_OBJECTS":"1", "GIT_LITERAL_PATHSPECS":"1", "LC_ALL":"C",
                    "GIT_CONFIG_COUNT":"0"})
        config = {"core.hooksPath": os.devnull, "core.fsmonitor":"false", "core.autocrlf":"false",
                  "core.protectNTFS":"true", "core.protectHFS":"true", "credential.helper":"",
                  "protocol.allow":"never", "protocol.https.allow":"always",
                  "http.followRedirects":"false", "http.sslVerify":"true", "http.proxy":"",
                  "fetch.recurseSubmodules":"false", "submodule.recurse":"false",
                  "commit.gpgSign":"false", "tag.gpgSign":"false", "gc.auto":"0",
                  "user.name":self.author, "user.email":self.email}
        if self.test_remote:
            config["protocol.file.allow"] = "always"
        if token:
            if not token.startswith("ghu_"):
                raise SyncError("Invalid GitHub session.")
            config["http.https://github.com/.extraHeader"] = "Authorization: Basic " + base64.b64encode(("x-access-token:"+token).encode()).decode()
        for i,(key,value) in enumerate(config.items()):
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
        env["GIT_CONFIG_COUNT"] = str(len(config))
        # The trusted bootstrap waits until Windows job containment is installed.
        script="import subprocess,sys;sys.exit(subprocess.call(sys.argv[1:],stdin=subprocess.DEVNULL))"
        process = subprocess.Popen([sys.executable,"-I","-S","-X","utf8","-c",_BOOTSTRAP,script,str(self.git),*args], cwd=cwd or self.path, env=env,
            shell=False, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}))
        job = None
        tasks = []
        try:
            if os.name == "nt":
                job = _WindowsJob(process)
            process.stdin.write(b"1"); process.stdin.flush(); process.stdin.close()
            tasks = [asyncio.create_task(asyncio.to_thread(_read, process.stdout)),
                     asyncio.create_task(asyncio.to_thread(_read, process.stderr)),
                     asyncio.create_task(asyncio.to_thread(process.wait))]
            stdout, stderr, code = await asyncio.wait_for(asyncio.shield(asyncio.gather(*tasks)), 60)
            if stdout[1] or stderr[1]:
                raise SyncError("Git output exceeds the safety limit.")
            if code not in allowed:
                raise SyncError("Git operation failed; inspect repository status. No automatic retry.")
            return stdout[0], code
        finally:
            if job:
                job.close()
            elif os.name != "nt":
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            if process.poll() is None:
                process.kill()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            else:
                await asyncio.to_thread(process.wait)
                for stream in (process.stdin,process.stdout, process.stderr):
                    stream.close()

    async def out(self,*args,**kwargs):
        stdout,_ = await self.run(*args,**kwargs)
        return stdout.decode("utf-8", errors="strict")

    def validate(self):
        if not self.path.is_dir() or _path(self.root,self.rel) != self.path:
            raise SyncError("Clone this repository in Axon first.")
        dot = self.path/".git"
        marker = dot/"axon-managed"
        config = dot/"config"
        if not dot.is_dir() or _linked(dot) or not marker.is_file() or _linked(marker) or not config.is_file() or _linked(config):
            raise SyncError("Not an Axon-managed repository.")
        if marker.stat().st_size > 256 or config.stat().st_size > 4096:
            raise SyncError("Git metadata changed externally.")
        expected = self.repo.lower()+"\n"+hashlib.sha256(config.read_bytes()).hexdigest()
        if marker.read_text(encoding="utf-8") != expected:
            raise SyncError("Git configuration changed externally.")
        for name in ("objects/info/alternates","objects/info/http-alternates","info/grafts","commondir","config.worktree"):
            if (dot/name).exists():
                raise SyncError("External Git metadata is not supported.")
        # The workspace OS account is trusted; no repository-controlled links.
        count=0
        for base, dirs, files in os.walk(self.path, followlinks=False):
            count+=len(dirs)+len(files)
            if count>100000: raise SyncError("Worktree exceeds managed safety limit.")
            for name in dirs+files:
                p = Path(base)/name
                info = p.lstat()
                if _linked(p) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)) or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
                    raise SyncError("Linked or special Git workspace file rejected.")

    async def head(self):
        return (await self.out("rev-parse","HEAD")).strip()

    async def branch(self):
        return branch_name((await self.out("symbolic-ref","--short","HEAD")).strip())

    async def status(self):
        return await self.out("status","--porcelain=v1","-z","--untracked-files=all","--no-renames")

    async def snapshot(self):
        self.validate()
        status = await self.status()
        h = hashlib.sha256()
        total = 0
        for row in status.split("\0"):
            if not row:
                continue
            path = row[3:]
            _portable(path)
            p = _path(self.path,path)
            h.update(row.encode()+b"\0")
            if p.is_file():
                size = p.stat().st_size
                h.update(str(size).encode()+b"\0")
                total += size
                if size > FILE_LIMIT or total > TOTAL_LIMIT:
                    raise SyncError("Changed files exceed snapshot limit.")
                with p.open("rb") as f:
                    for chunk in iter(lambda:f.read(65536),b""):
                        h.update(chunk)
        index = self.path/".git/index"
        if index.exists():
            if index.stat().st_size > LIMIT:
                raise SyncError("Git index exceeds safety limit.")
            h.update(index.read_bytes())
        merge = self.path/".git/MERGE_HEAD"
        return {"head":await self.head(),"branch":await self.branch(),"changes":status.replace("\0","\n"),
                "digest":h.hexdigest(),"merge":merge.read_text().strip() if merge.exists() else None}

    async def tree_check(self, ref):
        entries = await self.out("ls-tree","-r","-z",ref)
        seen = {}
        for row in entries.split("\0"):
            if not row:
                continue
            meta,path = row.split("\t",1)
            if meta.split()[0] not in ("100644","100755"):
                raise SyncError("Symlinks and submodules are not supported in managed checkout.")
            _portable(path)
            parts=path.split("/")
            for i in range(1,len(parts)+1):
                name="/".join(parts[:i]); old=seen.setdefault(name.casefold(),name)
                if old != name:
                    raise SyncError("Case-conflicting Git checkout paths.")

    async def fetch(self, token):
        await self.run("fetch","--no-recurse-submodules","--tags","--prune",self.remote,
                       "+refs/heads/*:refs/remotes/origin/*",token=token)

    async def clone(self, branch, expected, token):
        if self.path.exists():
            raise SyncError("Clone destination already exists.")
        self.path.parent.mkdir(parents=True,exist_ok=True)
        _path(self.root,self.rel)
        # Stage in the same parent; failures remove only this private temp dir.
        final=self.path
        with tempfile.TemporaryDirectory(prefix=".axon-clone-",dir=final.parent) as temp:
            stage=Path(temp)/"repo";stage.mkdir()
            self.path=stage
            try:
                await self.run("init","--template=","--initial-branch="+branch)
                await self.fetch(token)
                remote="refs/remotes/origin/"+branch
                actual=(await self.out("rev-parse",remote)).strip()
                if actual != expected:
                    raise SyncError("Remote branch changed after approval.")
                await self.tree_check(remote)
                await self.run("checkout","--no-overwrite-ignore","-B",branch,remote)
                config=stage/".git/config"
                (stage/".git/axon-managed").write_text(self.repo.lower()+"\n"+hashlib.sha256(config.read_bytes()).hexdigest(),encoding="utf-8")
                if final.exists():
                    raise SyncError("Clone destination already exists.")
                stage.rename(final)
            finally:
                self.path=final

    async def clean(self):
        if await self.status() or (self.path/".git/MERGE_HEAD").exists():
            raise SyncError("Commit or resolve all local changes before pulling or switching.")

    async def pull(self, branch, expected, token):
        await self.clean()
        if await self.branch()!=branch:
            raise SyncError("Switch to the selected branch first.")
        await self.fetch(token)
        ref="refs/remotes/origin/"+branch
        if (await self.out("rev-parse",ref)).strip()!=expected:
            raise SyncError("Remote branch changed after approval.")
        await self.tree_check(ref)
        _,code=await self.run("merge","--no-edit","--no-overwrite-ignore",ref,allowed=(0,1))
        if code and not (self.path/".git/MERGE_HEAD").exists():
            raise SyncError("Merge could not be performed.")
        return "Merge conflicts require resolution." if code else "Pull completed."

    async def commit(self, paths, message):
        staged=await self.out("diff","--cached","--name-only","-z")
        selected=set(paths)
        if set(staged.split("\0"))-{""}-selected:
            raise SyncError("Commit includes an unselected staged file.")
        changed={row[3:] for row in (await self.status()).split("\0") if row}
        if not selected.issubset(changed):
            raise SyncError("Commit may select only changed, non-ignored paths.")
        for path in paths:
            upload_path(path)
            _path(self.path,path)
        for path in paths:
            await self.run("add","--",path)
        if await self.out("diff","--name-only","--diff-filter=U"):
            raise SyncError("Resolve all conflicts first.")
        await self.run("commit","-m",message)
        return await self.head()

    async def resolve(self,path, choice, content=None):
        upload_path(path)
        conflicts=(await self.out("diff","--name-only","-z","--diff-filter=U")).split("\0")
        if path not in conflicts:
            raise SyncError("Selected path is not conflicted.")
        target=_path(self.path,path)
        if choice in ("ours","theirs"):
            await self.run("checkout","--"+choice,"--",path)
        else:
            if not target.is_file():
                raise SyncError("Manual resolution requires an existing regular file.")
            with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as f:
                temp=Path(f.name); f.write(content.encode("utf-8"))
            try:
                os.replace(temp,target)
            finally:
                temp.unlink(missing_ok=True)
        await self.run("add","--",path)

    async def push(self, branch, remote_head, token):
        if await self.branch()!=branch:
            raise SyncError("Switch to the selected branch first.")
        await self.clean()
        head=await self.head()
        if remote_head:
            # Require exact fetched head and fast-forward ancestry.
            ref="refs/remotes/origin/"+branch
            if (await self.out("rev-parse",ref)).strip()!=remote_head:
                raise SyncError("Pull the latest branch before pushing.")
            await self.run("merge-base","--is-ancestor",remote_head,head)
            revisions=[remote_head+".."+head]
        else:
            revisions=[head,"--not","--remotes=origin"]
        paths=await self.out("log","-m","--full-history","--no-renames","--format=","--name-only","-z",*revisions)
        for path in paths.split("\0"):
            if path:
                upload_path(path.strip("\n"))
        await self.run("push","--porcelain",self.remote,head+":refs/heads/"+branch,token=token)
        await self.run("update-ref","refs/remotes/origin/"+branch,head)
        return head
