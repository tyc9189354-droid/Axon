from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from PIL import Image

from app.skills.media import agent, tools


@pytest.fixture(autouse=True)
def opt_in(monkeypatch):
    monkeypatch.setenv("AXON_MEDIA_ENABLED", "true")
    monkeypatch.delenv("AXON_MEDIA_VIDEO_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


async def generate(root, prompt="Concept sunrise", cloud_allowed=False):
    return await agent.generate_media(Path(root), thread_id=str(uuid4()), prompt=prompt,
                                      cloud_allowed=cloud_allowed)


@pytest.mark.asyncio
async def test_real_offline_keyframes_narrated_video_and_subtitles(tmp_path, monkeypatch):
    # This is the required media-extra gate; absence of ffmpeg/flite is a failure.
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-send")
    monkeypatch.setenv("AXON_MEDIA_VIDEO_MODEL", tools._CLOUD_MODEL)

    async def forbidden(*args, **kwargs):
        pytest.fail("Cloud called in a local-only request")

    monkeypatch.setattr(agent, "cloud_video", forbidden)
    result = await generate(tmp_path, "A quiet mountain sunrise.")
    assert [entry["type"] for entry in result] == ["image", "image", "video", "text"]
    paths = [tmp_path / item["rel_path"] for item in result]
    assert all(p.is_file() and p.stat().st_size > 0 for p in paths)
    for path in paths[:2]:
        with Image.open(path) as image:
            assert image.size == (960, 540)
            assert image.format == "PNG"
    assert paths[0].read_bytes() != paths[1].read_bytes()
    assert paths[2].read_bytes()[4:8] == b"ftyp"
    data = json.loads(await tools.native("ffprobe", ["-v", "error", "-show_entries",
                            "stream=codec_type,codec_name", "-of", "json", "video.mp4"], paths[2].parent))
    assert {(stream["codec_type"], stream["codec_name"]) for stream in data["streams"]} == {
        ("video", "h264"), ("audio", "aac")
    }
    assert "A quiet mountain sunrise." in paths[3].read_text(encoding="utf-8")
    assert set(paths[0].parent.iterdir()) == set(paths)


@pytest.mark.asyncio
async def test_non_english_captions_and_local_narration(tmp_path):
    result = await generate(tmp_path, "寧靜山區的日出")
    captions = tmp_path / result[-1]["rel_path"]
    assert "寧靜山區的日出" in captions.read_text(encoding="utf-8")
    assert (tmp_path / result[2]["rel_path"]).stat().st_size > 1000


@pytest.mark.asyncio
async def test_approved_cloud_success_no_local(tmp_path, monkeypatch):
    monkeypatch.setenv("AXON_MEDIA_VIDEO_MODEL", tools._CLOUD_MODEL)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    calls = []

    async def cloud(prompt, path):
        calls.append(prompt)
        path.write_bytes(b"mock MP4")

    async def verify(*args):
        pass

    async def forbidden(*args):
        pytest.fail("Local fallback called after valid cloud response")

    monkeypatch.setattr(agent, "cloud_video", cloud)
    monkeypatch.setattr(agent, "validate_video", verify)
    monkeypatch.setattr(agent, "local_video", forbidden)
    result = await generate(tmp_path, cloud_allowed=True)
    assert calls == ["Concept sunrise"]
    assert len(result) == 1 and result[0]["type"] == "video"
    assert (tmp_path / result[0]["rel_path"]).read_bytes() == b"mock MP4"


@pytest.mark.asyncio
async def test_cloud_failure_single_attempt_then_real_offline_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("AXON_MEDIA_VIDEO_MODEL", tools._CLOUD_MODEL)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    calls = []

    async def cloud(prompt, path):
        calls.append(prompt)
        path.write_bytes(b"partial")
        raise tools.MediaToolError("simulated cloud failure")

    monkeypatch.setattr(agent, "cloud_video", cloud)
    result = await generate(tmp_path, cloud_allowed=True)
    assert len(calls) == 1
    assert [artifact["type"] for artifact in result] == ["image", "image", "video", "text"]
    assert list(tmp_path.rglob("cloud.mp4")) == []


@pytest.mark.asyncio
async def test_gpu_mutex_and_cancelled_output_cleanup(tmp_path, monkeypatch):
    first_entered, release = asyncio.Event(), asyncio.Event()
    count = 0

    async def local(prompt, directory):
        nonlocal count
        count += 1
        if count == 1:
            first_entered.set()
            (directory / "partial").write_bytes(b"partial")
            await release.wait()
        for name in ("keyframe01.png", "keyframe02.png", "video.mp4", "captions.srt"):
            (directory / name).write_bytes(b"test")
        return False

    monkeypatch.setattr(agent, "local_video", local)
    one = asyncio.create_task(generate(tmp_path))
    await asyncio.wait_for(first_entered.wait(), timeout=2)
    two = asyncio.create_task(generate(tmp_path))
    await asyncio.sleep(0.05)
    assert count == 1
    one.cancel()
    with pytest.raises(asyncio.CancelledError):
        await one
    result = await asyncio.wait_for(two, timeout=2)
    assert count == 2 and len(result) == 4
    assert not list(tmp_path.rglob("partial"))
    assert len(list((tmp_path / "media_outputs").iterdir())) == 1


@pytest.mark.asyncio
async def test_registry_entry_fails_closed_and_disabled_prompt(tmp_path, monkeypatch):
    with pytest.raises(tools.MediaToolError):
        await agent.run({}, "anything")
    with pytest.raises(tools.MediaToolError):
        await generate(tmp_path, "x" * 2001)
    monkeypatch.setenv("AXON_MEDIA_ENABLED", "false")
    with pytest.raises(tools.MediaToolError):
        await generate(tmp_path)
    assert not (tmp_path / "media_outputs").exists()


@pytest.mark.asyncio
async def test_media_output_symlink_rejected(tmp_path):
    target = tmp_path / "other"
    target.mkdir()
    (tmp_path / "media_outputs").symlink_to(target, target_is_directory=True)
    with pytest.raises(tools.MediaToolError):
        await generate(tmp_path)
    assert not list(target.iterdir())


@pytest.mark.asyncio
async def test_cloud_rest_fixed_origin_no_attachment_no_redirect(tmp_path, monkeypatch):
    monkeypatch.setenv("AXON_MEDIA_VIDEO_MODEL", tools._CLOUD_MODEL)
    monkeypatch.setenv("GEMINI_API_KEY", "demo-secret")
    payload = b"\x00\x00\x00\x0cftypmp42"
    response = {"status": "completed", "steps": [{"type": "model_output", "content": [
        {"type": "video", "mime_type": "video/mp4", "data": base64.b64encode(payload).decode()}
    ]}]}
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=response)

    client = httpx.AsyncClient

    def factory(**kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        return client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    output = tmp_path / "cloud.mp4"
    await tools.cloud_video("A quiet dawn", output)
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == tools._CLOUD_URL
    assert "demo-secret" not in str(request.url)
    assert request.headers["x-goog-api-key"] == "demo-secret"
    assert set(json.loads(request.content)) == {"model", "input", "response_format"}
    assert json.loads(request.content)["input"] == "A quiet dawn"
    assert output.read_bytes() == payload
