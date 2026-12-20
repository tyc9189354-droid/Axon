import base64
import hashlib
import json
from pathlib import Path
import time

import httpx
import pytest

from app.github.sync import GitHubSync, SyncError


HEAD, TREE, COMMIT = "1"*40, "2"*40, "3"*40
CONTENT = b"hello remote\n"

def blob_sha(data):
    return hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data, usedforsecurity=False).hexdigest()


class Remote:
    def __init__(self):
        self.head = HEAD
        self.events = []
        self.mode = "100644"
        self.token = "ghu_test_not_a_real_credential"

    def handler(self, request):
        method, path = request.method, request.url.path
        self.events.append((method, path, json.loads(request.content) if request.content and path.startswith("/repos/") else None))
        if request.url.host == "github.com":
            assert "authorization" not in request.headers
            if path == "/login/device/code":
                return httpx.Response(200, json={"verification_uri":"https://github.com/login/device","user_code":"ABCD-1234","device_code":"secret-device-code","interval":5,"expires_in":900})
            return httpx.Response(200,json={"access_token":self.token,"expires_in":3600})
        assert request.url.host == "api.github.com"
        assert request.headers["authorization"] == "Bearer "+self.token
        if path == "/user":
            return httpx.Response(200,json={"login":"owner"})
        if method == "GET" and "/git/ref/heads/" in path:
            return httpx.Response(200,json={"ref":"refs/heads/main","object":{"sha":self.head}})
        if method == "GET" and "/git/commits/" in path:
            return httpx.Response(200,json={"tree":{"sha":TREE}})
        if method == "GET" and "/git/trees/" in path:
            return httpx.Response(200,json={"truncated":False,"tree":[{"path":"hello.txt","mode":self.mode,"type":"blob","size":len(CONTENT),"sha":blob_sha(CONTENT)}]})
        if method == "GET" and "/git/blobs/" in path:
            return httpx.Response(200,json={"encoding":"base64","content":base64.b64encode(CONTENT).decode()})
        if method == "POST" and path.endswith("/git/blobs"):
            data=base64.b64decode(json.loads(request.content)["content"])
            return httpx.Response(201,json={"sha":blob_sha(data)})
        if method == "POST" and path.endswith("/git/trees"):
            assert json.loads(request.content)["base_tree"] == TREE
            return httpx.Response(201,json={"sha":"4"*40})
        if method == "POST" and path.endswith("/git/commits"):
            assert json.loads(request.content)["parents"] == [HEAD]
            return httpx.Response(201,json={"sha":COMMIT})
        if method == "PATCH" and "/git/refs/heads/" in path:
            assert json.loads(request.content) == {"sha":COMMIT,"force":False}
            self.head=COMMIT
            return httpx.Response(200,json={"object":{"sha":COMMIT}})
        raise AssertionError((method,path))


@pytest.fixture
def sync(tmp_path):
    remote=Remote()
    service=GitHubSync(tmp_path,transport=httpx.MockTransport(remote.handler))
    service.token=remote.token
    service.login="owner"
    service.expires=time.monotonic()+1000
    return service,remote


@pytest.mark.asyncio
async def test_device_flow_only_public_code_returned(sync):
    service,remote=sync
    result=await service.start("Iv1.publicid")
    assert result["user_code"] == "ABCD-1234" and "device_code" not in result
    assert (await service.poll())["pending"]
    service.device[3]=0
    assert await service.poll() == {"connected":True,"login":"owner"}
    assert remote.token not in str(service.status())
    service.disconnect()
    assert not service.status()["connected"]


@pytest.mark.asyncio
async def test_pull_overwrite_requires_exact_approval(sync):
    service,remote=sync
    files=await service.list_files("owner","repo","main")
    assert files["files"] == ["hello.txt"]
    plan=await service.prepare("pull","owner","repo","main",["hello.txt"])
    target=service.root/"projects/github/owner/repo/hello.txt"
    assert not target.exists()
    await service.apply(plan["id"])
    assert target.read_bytes()==CONTENT
    target.write_bytes(b"local work")
    plan=await service.prepare("pull","owner","repo","main",["hello.txt"])
    assert plan["files"][0]["change"]=="overwrite"
    target.write_bytes(b"new local work")
    with pytest.raises(SyncError,match="Local file changed"):
        await service.apply(plan["id"])
    assert target.read_bytes()==b"new local work"


@pytest.mark.asyncio
async def test_push_batch_atomic_and_no_automatic_write(sync):
    service,remote=sync
    root=service.root/"projects/github/owner/repo"
    root.mkdir(parents=True)
    (root/"hello.txt").write_bytes(b"updated")
    (root/"new.py").write_bytes(b"print(1)")
    plan=await service.prepare("push","owner","repo","main",["hello.txt","new.py"],"Add code")
    assert not any(m in {"POST","PATCH"} for m,_,_ in remote.events)
    assert await service.apply(plan["id"]) == {"ok":True,"commit":COMMIT}
    assert len([event for event in remote.events if event[0]=="PATCH"])==1
    with pytest.raises(SyncError):
        await service.apply(plan["id"])


@pytest.mark.asyncio
async def test_remote_advance_rejects_without_write(sync):
    service,remote=sync
    plan=await service.prepare("pull","owner","repo","main",["hello.txt"])
    remote.head="5"*40
    with pytest.raises(SyncError,match="Remote branch advanced"):
        await service.apply(plan["id"])
    assert not (service.root/"projects").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("path",["../secret","/absolute",".git/config",".env","secret.key","foo\\bar",".ssh/id_ed25519"])
async def test_bad_paths(sync,path):
    service,_=sync
    with pytest.raises(ValueError):
        await service.prepare("pull","owner","repo","main",[path])


@pytest.mark.asyncio
async def test_remote_symlink_rejected(sync):
    service,remote=sync
    remote.mode="120000"
    with pytest.raises(SyncError):
        await service.prepare("pull","owner","repo","main",["hello.txt"])


@pytest.mark.asyncio
async def test_local_symlink_and_hardlink_rejected(sync):
    service,_=sync
    root=service.root/"projects/github/owner/repo"
    root.mkdir(parents=True)
    source=service.root/"outside"
    source.write_text("private")
    try:
        (root/"hello.txt").symlink_to(source)
    except OSError:
        pytest.skip("symlink unavailable on this runner")
    with pytest.raises(ValueError):
        await service.prepare("pull","owner","repo","main",["hello.txt"])
    (root/"hello.txt").unlink()
    (root/"hello.txt").hardlink_to(source)
    with pytest.raises(SyncError):
        await service.prepare("push","owner","repo","main",["hello.txt"],"test")
