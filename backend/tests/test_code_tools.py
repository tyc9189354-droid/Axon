import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

import aiosqlite
import pytest

from app.agents.coder import coder_plan, prepare_coder_action
from app.config import MockLLM, ModelRouter
from app.memory.audit import AuditStore
from app.tools.code_tools import (
    CoderToolError, MAX_ERROR_CONTEXT, MAX_FILE_BYTES, MAX_OUTPUT_BYTES,
    _run_trusted_python, execute_coder_action, prepare_operation,
)


@asynccontextmanager
async def audit_for(path):
    async with aiosqlite.connect(path) as conn:
        audit = AuditStore(conn)
        await audit.setup()
        yield audit


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "workspace"
    path = root / "projects" / "test"
    path.mkdir(parents=True)
    return root, path


def make(root, op, path="projects/test/note.py", **kwargs):
    return prepare_operation({"op": op, "path": path, **kwargs}, str(uuid4()), root)


@pytest.mark.asyncio
async def test_write_read_delete_exact_approval_no_raw_content(project, tmp_path):
    root, path = project
    sample = path / "note.py"
    private = "秘密\n"
    create = make(root, "write", content=private)
    async with audit_for(tmp_path / "db.sqlite") as audit:
        with pytest.raises(CoderToolError):
            await execute_coder_action(create, root, audit)
        assert not sample.exists()
        assert await audit.decide(create, "approve")
        altered = {**create, "operation": {**create["operation"], "content": "other"}}
        with pytest.raises(CoderToolError):
            await execute_coder_action(altered, root, audit)
        result = await execute_coder_action(create, root, audit)
        assert sample.read_bytes() == private.encode()
        assert result["artifacts"][0]["rel_path"] == "projects/test/note.py"
        assert private.strip() not in repr(result)
        with pytest.raises(CoderToolError):
            await execute_coder_action(create, root, audit)
        read = make(root, "read")
        assert await audit.decide(read, "approve")
        result = await execute_coder_action(read, root, audit)
        assert result["artifacts"][0]["rel_path"] == "projects/test/note.py"
        assert private.strip() not in repr(result)
        overwrite = make(root, "write", content="new")
        assert await audit.decide(overwrite, "approve")
        await execute_coder_action(overwrite, root, audit)
        assert sample.read_text() == "new"
        delete = make(root, "delete")
        assert await audit.decide(delete, "reject")
        with pytest.raises(CoderToolError):
            await execute_coder_action(delete, root, audit)
        assert sample.exists()
        delete = make(root, "delete")
        assert await audit.decide(delete, "approve")
        await execute_coder_action(delete, root, audit)
        assert not sample.exists()
        events = await audit.events(create["thread_id"])
        assert private.strip() not in repr(events)
        assert any(e["event"] == "coder_write" and e["outcome"].startswith("invoked:") for e in events)


@pytest.mark.asyncio
async def test_durable_replay_and_stale_snapshot(project, tmp_path):
    root, path = project
    target = path / "note.py"
    target.write_text("before")
    pending = make(root, "delete")
    async with audit_for(tmp_path / "db.sqlite") as audit:
        assert await audit.decide(pending, "approve")
    target.write_text("changed")
    async with audit_for(tmp_path / "db.sqlite") as audit:
        with pytest.raises(CoderToolError):
            await execute_coder_action(pending, root, audit)
        assert target.read_text() == "changed"
    async with audit_for(tmp_path / "db.sqlite") as audit:
        with pytest.raises(CoderToolError):
            await execute_coder_action(pending, root, audit)
        assert target.exists()


@pytest.mark.asyncio
async def test_new_file_race_never_overwrites(project, tmp_path):
    root, path = project
    pending = make(root, "write", content="model")
    target = path / "note.py"
    target.write_text("existing")
    async with audit_for(tmp_path / "db.sqlite") as audit:
        assert await audit.decide(pending, "approve")
        with pytest.raises(CoderToolError):
            await execute_coder_action(pending, root, audit)
    assert target.read_text() == "existing"


@pytest.mark.parametrize("path", [
    "../bad", "/etc/passwd", "C:/project/file", "projects/test/../secret",
    "documents/a.pdf", "projects/test/.git/config", "projects/test//x",
    "projects/test/file:stream", "projects/test/CON", "projects/test",
])
def test_unsafe_paths(project, path):
    root, _ = project
    with pytest.raises(CoderToolError):
        make(root, "write", path, content="x")


def test_symlink_hardlink_and_bounded_file(project, tmp_path):
    root, path = project
    outside = tmp_path / "outside.txt"
    outside.write_text("not project")
    hard = path / "hard.txt"
    os.link(outside, hard)
    with pytest.raises(CoderToolError):
        make(root, "read", "projects/test/hard.txt")
    try:
        (path / "link.txt").symlink_to(outside)
    except OSError:
        # Windows may disable symlinks for the runner's identity; hard link
        # and lexical traversal tests still run on that platform.
        pass
    else:
        with pytest.raises(CoderToolError):
            make(root, "read", "projects/test/link.txt")
    big = path / "big.txt"
    big.write_bytes(b"x" * (MAX_FILE_BYTES + 1))
    with pytest.raises(CoderToolError):
        make(root, "read", "projects/test/big.txt")


@pytest.mark.asyncio
async def test_mkdir_and_fresh_venv_diagnostic_no_project_code(project, tmp_path):
    root, path = project
    marker = path / "executed"
    source = path / "note.py"
    source.write_text("from pathlib import Path\nPath(" + repr(str(marker)) + ").write_text('unsafe')\n")
    async with audit_for(tmp_path / "db.sqlite") as audit:
        mkdir = make(root, "mkdir", "projects/other")
        assert await audit.decide(mkdir, "approve")
        await execute_coder_action(mkdir, root, audit)
        assert (root / "projects/other").is_dir()
        for op, rel in (("venv_info", "projects/test"), ("syntax_check", "projects/test/note.py")):
            action = make(root, op, rel)
            assert await audit.decide(action, "approve")
            result = await execute_coder_action(action, root, audit)
            assert result["summary"]
    assert not marker.exists()
    assert not list(path.glob(".axon-venv-*"))


@pytest.mark.asyncio
async def test_syntax_failure_and_no_arbitrary_command(project, tmp_path):
    root, path = project
    (path / "note.py").write_text("invalid !!!!")
    with pytest.raises(CoderToolError):
        prepare_operation({"op":"run", "path":"projects/test", "command":"python note.py"}, str(uuid4()), root)
    action = make(root, "syntax_check")
    async with audit_for(tmp_path / "db.sqlite") as audit:
        assert await audit.decide(action, "approve")
        with pytest.raises(CoderToolError, match="failed safely"):
            await execute_coder_action(action, root, audit)
        assert any(e["outcome"] == "failed" for e in await audit.events(action["thread_id"]))


@pytest.mark.asyncio
async def test_trusted_process_utf8_output_bounds_and_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "PRIVATE")
    script = (
        "import os,sys\n"
        "assert 'GEMINI_API_KEY' not in os.environ\n"
        "assert os.environ['PYTHONUTF8'] == '1'\n"
        "sys.stdout.buffer.write(b'x'*100000+b'\\xe7\\xa7\\x98\\xff')\n"
        "sys.stderr.buffer.write(b'x'*100000+b'\\xff')\n"
    )
    result = await _run_trusted_python(Path(sys.executable), script, [], cwd=tmp_path)
    assert result.returncode == 0
    assert len(result.stdout.encode("utf-8")) <= MAX_OUTPUT_BYTES + 3
    assert result.stdout.endswith("秘�")
    assert len(result.stderr) <= MAX_ERROR_CONTEXT
    assert result.stderr.endswith("�")


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_trusted_process_timeout_cancels_descendants(tmp_path, cancel):
    marker = tmp_path / "descendant"
    started = tmp_path / "started"
    script = """
import subprocess,sys,time,pathlib
subprocess.Popen([sys.executable, '-I', '-S', '-c',
                  'import time,pathlib,sys; time.sleep(3); pathlib.Path(sys.argv[1]).write_text("ran")', sys.argv[1]])
pathlib.Path(sys.argv[2]).touch()
time.sleep(10)
"""
    task = asyncio.create_task(_run_trusted_python(
        Path(sys.executable), script, [str(marker), str(started)], cwd=tmp_path, timeout=60 if cancel else 1.5,
    ))
    if cancel:
        async with asyncio.timeout(5):
            while not started.exists():
                await asyncio.sleep(0.03)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(CoderToolError, match="timed out"):
            await task
        assert started.exists()
    # The child would write its marker three seconds after spawn if not killed.
    await asyncio.sleep(3.1)
    assert not marker.exists()


@pytest.mark.asyncio
async def test_coder_planning_proposal_and_plain_text_compatibility(project):
    root, _ = project
    state = {"thread_id": str(uuid4()), "mode": "local_only", "current_task":"Create a file"}
    router = ModelRouter(local=MockLLM(json.dumps({"op":"write", "path":"projects/test/note.py", "content":"hi"})))
    result = await coder_plan(router, state)
    pending = prepare_coder_action(result, state, root)
    assert pending["kind"] == "coder_tool"
    assert pending["thread_id"] == state["thread_id"]
    assert not (root / "projects/test/note.py").exists()
    assert prepare_coder_action("plain plan", state, root) is None
    with pytest.raises(CoderToolError):
        prepare_coder_action('{"op":"shell","path":"projects/test"}', state, root)
    with pytest.raises(CoderToolError):
        prepare_coder_action("{bad json", state, root)
