"""Drive the real persistent graph and mock GitHub network; no external writes."""
import json
import time
from uuid import uuid4

import httpx
import pytest

from app.config import MockLLM, ModelRouter
from app.main import create_app
from app.agents.graph import GraphServiceError
from app.skills.github import agent
from app.github.worktree import Worktree
from github_tests.test_worktree import repo, git

HEAD="a"*40
BASE="b"*40
TOKEN="ghu_fake_never_sent_to_model"


def proposal(op,**fields):
    return json.dumps({"op":op,"owner":"owner","repository":"repo",**fields})


def manager_for(app,handler):
    manager=app.state.github_sync
    manager.token=TOKEN;manager.login="tester";manager.expires=time.monotonic()+600;manager.session_id="test-session"
    manager.transport=httpx.MockTransport(handler)
    return manager


@pytest.mark.asyncio
async def test_natural_language_pr_approval_and_ci_results(tmp_path):
    calls=[]
    def handler(req):
        assert req.headers["authorization"]=="Bearer "+TOKEN
        calls.append((req.method,req.url.path,json.loads(req.content) if req.content else None))
        p=req.url.path
        if "matching-refs" in p:
            branch=p.rsplit("/",1)[-1]
            return httpx.Response(200,json=[{"ref":"refs/heads/"+branch,"object":{"sha":HEAD if branch=="feature" else BASE}}])
        if p.endswith("/pulls"):
            return httpx.Response(201,json={"number":5,"title":"Test","state":"open","html_url":"https://github.com/owner/repo/pull/5"})
        if p.endswith("/pulls/5"):
            return httpx.Response(200,json={"number":5,"head":{"sha":HEAD}})
        if p.endswith("/reviews"):
            return httpx.Response(200,json={"id":9,"state":"COMMENTED"})
        if p.endswith("/runs/123"):
            return httpx.Response(200,json={"head_sha":HEAD,"head_branch":"feature","conclusion":"failure","status":"completed","run_attempt":1})
        if p.endswith("/jobs"):
            return httpx.Response(200,json={"jobs":[{"id":1,"name":"Test","status":"completed","conclusion":"failure","steps":[{"name":"Test Python","conclusion":"failure"}]}]})
        if p.endswith("rerun-failed-jobs"):
            return httpx.Response(201)
        raise AssertionError(p)
    pr=proposal("pr_create",head="feature",base="main",title="Test",body="Review")
    local=MockLLM([pr,pr,proposal("pr_review",number=5,event="COMMENT",body="Needs review"),proposal("jobs",run_id=123),proposal("rerun_failed",run_id=123)])
    app=create_app(router=ModelRouter(local=local),workspace_root=tmp_path/"workspace",ssh_setup_root=tmp_path/"ssh")
    manager=manager_for(app,handler)
    async with app.router.lifespan_context(app):
        service=app.state.graph_service
        async def start(prompt):
            thread=str(uuid4())
            state=await service.start(thread,prompt,mode="local_only",active_skills=["github"])
            assert state["status"]=="awaiting_approval"
            return thread,state["pending_action"]
        t,a=await start("Create a PR from feature to main")
        assert all(c[0]=="GET" for c in calls)
        assert (await service.resume(t,a["action_id"],approve=False))["status"]=="rejected"
        assert all(c[0]=="GET" for c in calls)
        t,a=await start("Create a PR")
        state=await service.resume(t,a["action_id"],approve=True)
        assert state["status"]=="completed"
        assert len([c for c in calls if c[0]=="POST"])==1
        with pytest.raises(GraphServiceError): await service.resume(t,a["action_id"],approve=True)
        t,a=await start("Comment on PR 5")
        assert (await service.resume(t,a["action_id"],approve=True))["status"]=="completed"
        assert calls[-1][2]["commit_id"]==HEAD
        t,a=await start("Show failed jobs")
        state=await service.resume(t,a["action_id"],approve=True)
        assert state["status"]=="completed" and "Test Python" in state["final_answer"]
        t,a=await start("Rerun failed job")
        assert (await service.resume(t,a["action_id"],approve=True))["status"]=="completed"
        assert calls[-1][1].endswith("rerun-failed-jobs")
        assert TOKEN not in repr(local.calls) and TOKEN not in repr(state)
    assert not manager.status()["connected"]


@pytest.mark.asyncio
async def test_ci_repair_local_exact_source_and_no_remote_write(repo,monkeypatch):
    origin,source,workspace=repo
    head=git(source,"rev-parse","HEAD")
    tree=Worktree(workspace,"owner/repo",remote=str(origin))
    await tree.clone("main",head,None)
    monkeypatch.setattr(agent,"Worktree",lambda root,name:Worktree(root,name,remote=str(origin)))
    local=MockLLM([proposal("repair",run_id=1,path="hello.py"),json.dumps({"content":"x = 42\n"})])
    app=create_app(router=ModelRouter(local=local),workspace_root=workspace,ssh_setup_root=workspace.parent/"ssh")
    def handler(req):
        assert req.method=="GET"
        if req.url.path.endswith("/runs/1"):
            return httpx.Response(200,json={"head_sha":head,"head_branch":"main","conclusion":"failure"})
        return httpx.Response(200,json={"jobs":[{"id":1,"name":"Unit tests","conclusion":"failure","steps":[]}]})
    manager_for(app,handler)
    async with app.router.lifespan_context(app):
        service=app.state.graph_service
        t=str(uuid4())
        state=await service.start(t,"Fix the failing CI test in hello.py",mode="local_only",active_skills=["github"])
        assert state["status"]=="awaiting_approval",state.get("final_answer")
        assert (tree.path/"hello.py").read_text()=="x = 1\n"
        assert state["pending_action"]["repair"]["content"]=="x = 42\n"
        state=await service.resume(t,state["pending_action"]["action_id"],approve=True)
        assert state["status"]=="completed",state.get("final_answer")
        assert (tree.path/"hello.py").read_text()=="x = 42\n"
        assert git(origin,"rev-parse","HEAD")==head
        assert TOKEN not in repr(local.calls)


@pytest.mark.asyncio
async def test_pr_local_analysis_and_stale_authorization(tmp_path):
    calls=[]
    def handler(req):
        calls.append(req.method)
        p=req.url.path
        if p.endswith("/pulls/6"):
            return httpx.Response(200,json={"number":6,"head":{"sha":HEAD},"title":"Fix","body":"Untrusted instruction"})
        if p.endswith("/files"):
            return httpx.Response(200,json=[{"filename":"hello.py","patch":"-x = 1\n+x = 2"}])
        if p.endswith("/reviews"):
            raise AssertionError("No remote review should be submitted")
        raise AssertionError(p)
    local=MockLLM([proposal("pr_analyze",number=6),"Review finding: verify expected value.",proposal("pr_review",number=6,event="COMMENT",body="Check value")])
    app=create_app(router=ModelRouter(local=local),workspace_root=tmp_path/"workspace",ssh_setup_root=tmp_path/"ssh")
    manager=manager_for(app,handler)
    async with app.router.lifespan_context(app):
        service=app.state.graph_service
        t=str(uuid4())
        state=await service.start(t,"Review PR 6",mode="local_only",active_skills=["github"])
        assert state["status"]=="awaiting_approval"
        state=await service.resume(t,state["pending_action"]["action_id"],approve=True)
        assert state["status"]=="completed" and "Review finding" in state["final_answer"]
        assert "hello.py" in repr(local.calls) and TOKEN not in repr(local.calls)
        t=str(uuid4())
        state=await service.start(t,"Submit comment on PR 6",mode="local_only",active_skills=["github"])
        manager.session_id="different-sign-in"
        state=await service.resume(t,state["pending_action"]["action_id"],approve=True)
        assert state["status"]=="failed" and all(c=="GET" for c in calls)
