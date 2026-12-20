"""Exercise explicit local media activation via the real packaged UI and API.

This is an opt-in test, not part of normal core collection. It requires the
media extra, trusted FFmpeg/ffprobe with libflite, and Playwright Chromium (or
AXON_CHROMIUM_PATH). No cloud model or media API is contacted.
"""
from pathlib import Path
import json
import subprocess

from playwright.sync_api import expect

from app.models.router import MockLLM, ModelRouter
from e2e.harness import live_backend, route
from e2e.test_studio import studio, page_for, connect, new_session, submit


def _assert_no_credential_in_dom(page, token):
    # Boolean-only evaluation prevents an assertion from dumping credentials.
    assert page.evaluate(
        """token => !document.documentElement.outerHTML.includes(token)
            && !Array.from(document.querySelectorAll('input')).some(e => e.value.includes(token))
            && !Array.from(document.querySelectorAll('img,video,audio,a')).some(
                e => (e.getAttribute('src') || e.getAttribute('href') || '').includes(token))""",
        token,
    )


def _video_metadata(path: Path):
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
    )
    data = json.loads(completed.stdout)
    assert {"video", "audio"}.issubset({stream["codec_type"] for stream in data["streams"]})
    assert float(data["format"]["duration"]) > 0


def test_explicit_media_preview_download_and_session_isolation(tmp_path, monkeypatch, studio):
    monkeypatch.setenv("AXON_MEDIA_ENABLED", "true")
    # Force offline operation even when the developer has configured providers.
    monkeypatch.delenv("AXON_MEDIA_VIDEO_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    local = MockLLM([route(answer="Ordinary request completed.")])
    cloud = MockLLM([route(answer="Unexpected cloud call.")])
    router = ModelRouter(local=local, gemini=cloud)

    with live_backend(tmp_path, router) as backend, page_for(studio, backend) as page:
        connect(page, backend)
        page.get_by_label("Run mode").select_option("local_only")
        media = page.get_by_role("checkbox", name="Enable Media skill", exact=True)
        expect(media).to_be_enabled()
        expect(media).not_to_be_checked()
        gallery = page.get_by_role("region", name="Media gallery")
        expect(gallery).to_have_count(0)
        assert not (backend.workspace / "media_outputs").exists()

        # An ordinary prompt must not accidentally invoke the optional skill.
        submit(page, "Ordinary local request")
        expect(page.locator(".thread-meta span")).to_have_text("completed", timeout=20_000)
        expect(page.locator(".message-list")).to_contain_text("Ordinary request completed.")
        expect(media).not_to_be_checked()
        expect(gallery).to_have_count(0)
        assert not (backend.workspace / "media_outputs").exists()
        assert len(local.calls) == 1 and not cloud.calls

        # Slash command expresses the explicit activation; the raw prompt is
        # stripped before dispatch and no paid generation can run in local-only mode.
        new_session(page, "local_only")
        expect(media).not_to_be_checked()
        submit(page, "/media A quiet mountain sunrise.")
        expect(page.locator(".thread-meta span")).to_have_text("completed", timeout=75_000)
        expect(media).to_be_checked()
        expect(gallery).to_be_visible()
        thread_id = page.locator(".thread-meta code").inner_text()
        assert len(local.calls) == 1 and not cloud.calls
        image_files = sorted((backend.workspace / "media_outputs").rglob("*.png"))
        videos = sorted((backend.workspace / "media_outputs").rglob("*.mp4"))
        assert image_files and len(videos) == 1
        _video_metadata(videos[0])

        # Only the specific, safe preview is displayed, and it is loaded from an
        # authenticated fetch and assigned a revocable local blob URL.
        image_card = gallery.locator(".media-card").filter(has_text=image_files[0].name)
        expect(image_card).to_have_count(1)
        image_card.get_by_role("button", name="Preview media", exact=True).click()
        image = gallery.locator("img[src^='blob:']")
        expect(image).to_be_visible()
        image.evaluate("img => img.decode()")
        assert image.evaluate("img => img.naturalWidth > 0 && img.naturalHeight > 0")
        _assert_no_credential_in_dom(page, backend.token)
        page.get_by_role("button", name="Close media", exact=True).click()
        expect(image).to_have_count(0)

        video_card = gallery.locator(".media-card").filter(has_text=videos[0].name)
        expect(video_card).to_have_count(1)
        video_card.get_by_role("button", name="Preview media", exact=True).click()
        video = gallery.locator("video[src^='blob:']")
        expect(video).to_be_visible()
        assert video.evaluate("el => el.controls && !el.autoplay")
        page.wait_for_function("""() => {
            const video = document.querySelector('video[src^="blob:"]');
            return video && video.readyState >= 1 && Number.isFinite(video.duration) && video.duration > 0;
        }""", timeout=20_000)
        _assert_no_credential_in_dom(page, backend.token)
        with page.expect_download() as info:
            video_card.get_by_role("button", name="Download", exact=True).click()
        assert info.value.suggested_filename == videos[0].name
        assert info.value.path().read_bytes() == videos[0].read_bytes()

        # A new session has no previous media gallery, active skill, or video
        # element. The original thread can restore its artifacts from SQLite.
        new_session(page, "local_only")
        expect(gallery).to_have_count(0)
        expect(page.locator("video[src^='blob:']")).to_have_count(0)
        expect(media).not_to_be_checked()
        page.reload()
        connect(page, backend)
        page.get_by_label("Thread ID to restore").fill(thread_id)
        page.get_by_role("button", name="Restore session").click()
        expect(gallery).to_be_visible(timeout=15_000)
        expect(gallery.locator(".media-card").filter(has_text=videos[0].name)).to_have_count(1)
        _assert_no_credential_in_dom(page, backend.token)
        assert not cloud.calls


def test_paid_media_requires_exact_visible_approval(tmp_path, monkeypatch, studio):
    """Mock paid boundary: rejection is inert and approved payload executes once."""
    from app.skills.media import agent

    monkeypatch.setenv("AXON_MEDIA_ENABLED", "true")
    monkeypatch.delenv("AXON_MEDIA_VIDEO_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(agent, "cloud_configured", lambda: True)
    original_generate = agent.generate_media
    calls = []

    async def mocked_paid_generation(workspace_root, *, thread_id, prompt, cloud_allowed):
        calls.append((thread_id, prompt, cloud_allowed))
        # The provider is mocked at the paid execution boundary; generate real
        # local artifacts rather than crossing a network or faking media files.
        return await original_generate(workspace_root, thread_id=thread_id, prompt=prompt, cloud_allowed=False)

    monkeypatch.setattr(agent, "generate_media", mocked_paid_generation)
    provider = MockLLM([route(answer="Unexpected supervisor call.")])
    with live_backend(tmp_path, ModelRouter(local=provider, gemini=provider)) as backend, page_for(studio, backend) as page:
        connect(page, backend)
        page.get_by_label("Run mode").select_option("hybrid")
        page.get_by_role("checkbox", name="Enable Media skill", exact=True).check()
        submit(page, "Do not approve this cloudy sky.")
        expect(page.locator(".thread-meta span")).to_have_text("awaiting approval")
        pending = page.get_by_role("region", name="Pending action")
        expect(pending).to_contain_text("Paid cloud media generation may incur charges")
        expect(pending).to_contain_text("Do not approve this cloudy sky.")
        assert not calls and not provider.calls
        assert not (backend.workspace / "media_outputs").exists()
        page.get_by_role("button", name="Reject action", exact=True).click()
        expect(page.locator(".thread-meta span")).to_have_text("rejected")
        assert not calls and not (backend.workspace / "media_outputs").exists()

        new_session(page, "hybrid")
        submit(page, "/media An approved bright sunrise.")
        expect(page.locator(".thread-meta span")).to_have_text("awaiting approval")
        expect(pending).to_contain_text("An approved bright sunrise.")
        thread_id = page.locator(".thread-meta code").inner_text()
        # Approval remains bound to the exact stored prompt on reconnection.
        page.reload()
        connect(page, backend)
        page.get_by_label("Thread ID to restore").fill(thread_id)
        page.get_by_role("button", name="Restore session").click()
        expect(pending).to_contain_text("An approved bright sunrise.")
        approve = page.get_by_role("button", name="Approve action", exact=True)
        expect(approve).to_be_enabled(timeout=15_000)
        assert not calls and not provider.calls
        approve.click()
        expect(page.locator(".thread-meta span")).to_have_text("completed", timeout=75_000)
        expect(page.get_by_role("region", name="Media gallery")).to_be_visible()
        expect(approve).to_have_count(0)
        assert calls == [(thread_id, "An approved bright sunrise.", True)]
        assert not provider.calls
        _assert_no_credential_in_dom(page, backend.token)
