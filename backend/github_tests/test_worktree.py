import subprocess
from pathlib import Path
import pytest

from app.github.sync import SyncError
from app.github.worktree import Worktree
from app.skills.github.agent import validate, snapshot, effect


def git(cwd,*args):
    return subprocess.check_output(["git","-c","user.name=Test","-c","user.email=test@example.com",*args],cwd=cwd).decode().strip()


@pytest.fixture
def repo(tmp_path):
    origin=tmp_path/"origin";origin.mkdir()
    git(origin,"init","--bare","--initial-branch=main")
    source=tmp_path/"source";source.mkdir()
    git(source,"init","--initial-branch=main")
    (source/"hello.py").write_text("x = 1\n")
    git(source,"add","hello.py");git(source,"commit","-m","initial")
    git(source,"push",str(origin),"main")
    workspace=tmp_path/"workspace";workspace.mkdir()
    return origin,source,workspace


@pytest.mark.asyncio
async def test_full_git_history_branch_conflict_and_push(repo):
    origin,source,workspace=repo
    tree=Worktree(workspace,"owner/repo",remote=str(origin))
    original=git(source,"rev-parse","HEAD")
    await tree.clone("main",original,None)
    assert await tree.head()==original
    tree.validate()
    assert (tree.path/"hello.py").read_text()=="x = 1\n"
    await tree.run("branch","feature")
    await tree.run("checkout","feature")
    (tree.path/"hello.py").write_text("x = 2\n")
    await tree.commit(["hello.py"],"feature")
    await tree.push("feature",None,None)
    assert git(origin,"rev-parse","feature")==await tree.head()
    await tree.run("checkout","main")
    (tree.path/"hello.py").write_text("x = 3\n")
    await tree.commit(["hello.py"],"local")
    (source/"hello.py").write_text("x = 4\n")
    git(source,"commit","-am","remote");git(source,"push",str(origin),"main")
    remote=git(source,"rev-parse","HEAD")
    assert "conflicts" in await tree.pull("main",remote,None)
    assert (await tree.snapshot())["merge"]==remote
    await tree.resolve("hello.py","theirs")
    assert (tree.path/"hello.py").read_text()=="x = 4\n"
    await tree.commit(["hello.py"],"merge")
    await tree.push("main",remote,None)
    assert git(origin,"rev-parse","main")==await tree.head()
    assert len(git(origin,"rev-list","main").splitlines())==4


@pytest.mark.asyncio
async def test_dirty_and_stale_and_config(repo):
    origin,source,workspace=repo
    tree=Worktree(workspace,"owner/repo",remote=str(origin))
    original=git(source,"rev-parse","HEAD")
    with pytest.raises(SyncError,match="changed"):
        await tree.clone("main","0"*40,None)
    assert not tree.path.exists()
    await tree.clone("main",original,None)
    before=await tree.snapshot()
    (tree.path/"hello.py").write_text("changed")
    assert before!=await tree.snapshot()
    with pytest.raises(SyncError,match="local changes"):
        await tree.pull("main",original,None)
    with pytest.raises(SyncError):
        await tree.commit([".github/workflows/evil.yml"],"unsafe")
    with (tree.path/".git/config").open("a") as f: f.write("\n[alias]\n evil = !oops\n")
    with pytest.raises(SyncError,match="configuration"):
        tree.validate()


@pytest.mark.parametrize("op",[
    {"op":"push","branch":"--force"}, {"op":"commit","paths":[".env"],"message":"secret"},
    {"op":"pr_review","number":True,"event":"APPROVE","body":""},
    {"op":"commit","paths":["../secret"],"message":"x"},
    {"op":"resolve","path":"hello.py","choice":"shell"},
])
def test_validation(op):
    with pytest.raises((ValueError,TypeError)):
        validate({"owner":"owner","repository":"repo",**op})
