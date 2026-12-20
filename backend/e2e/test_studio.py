"""Actual packaged frontend, real local HTTP/WebSocket, SQLite and tools.

Run from backend with `uv run --locked pytest -q e2e` after npm run build.
Install Playwright Chromium or set AXON_CHROMIUM_PATH to a compatible executable.
"""
from contextlib import contextmanager
import os
import re
import sys
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from app.models.router import MockLLM, ModelRouter
from e2e.harness import BlockingMock, frontend_server, live_backend, route, write_proposal


@pytest.fixture(scope="module")
def studio():
    with frontend_server() as origin, sync_playwright() as playwright:
        options = {"args": ["--no-proxy-server", "--disable-background-networking"]}
        if executable := os.environ.get("AXON_CHROMIUM_PATH"):
            options["executable_path"] = executable
        browser = playwright.chromium.launch(**options)
        try:
            yield browser, origin
        finally:
            browser.close()


@contextmanager
def page_for(studio, backend):
    browser, origin = studio
    context = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 1000})
    context.set_default_timeout(15_000)
    allowed = {urlsplit(origin).netloc, urlsplit(backend.base).netloc}
    context.route("**/*", lambda request: request.continue_()
                  if urlsplit(request.request.url).netloc in allowed else request.abort())
    page = context.new_page()
    try:
        page.goto(origin)
        yield page
    finally:
        context.close()


def connect(page, backend, *, bad=False):
    page.get_by_label("Backend address").fill(backend.base)
    page.get_by_label("Session token").fill("incorrect-test-token" if bad else backend.token)
    page.get_by_role("button", name="Connect", exact=True).click()
    expect(page.get_by_role("button", name="Connection unavailable" if bad else "Connected",
                            exact=True)).to_be_visible(timeout=15_000)


def submit(page, prompt):
    page.get_by_label("Describe a task").fill(prompt)
    send = page.get_by_role("button", name="Send", exact=True)
    expect(send).to_be_enabled(timeout=15_000)
    send.click()


def status(page, expected):
    expect(page.locator(".thread-meta span")).to_have_text(expected, timeout=15_000)


def new_session(page, mode="local_only"):
    page.get_by_role("button", name="New session", exact=True).first.click()
    page.get_by_label("Run mode").select_option(mode)


def test_auth_modes_and_isolated_sessions(tmp_path, studio):
    local = MockLLM([route(answer="Local offline answer"), "Hybrid local coding plan"])
    cloud = MockLLM([route(answer="Gemini offline answer"), route("coder"), route(answer="Hybrid offline answer")])
    with live_backend(tmp_path, ModelRouter(local=local, gemini=cloud)) as backend, page_for(studio, backend) as page:
        connect(page, backend, bad=True)
        expect(page.get_by_role("button", name="Send", exact=True)).to_be_disabled()
        connect(page, backend)
        expect(page.get_by_label("Supervisor routing to reader and coder")).to_be_visible()
        media = page.get_by_role("checkbox", name=re.compile("media", re.I))
        expect(media).to_be_disabled()
        expect(media).not_to_be_checked()
        assert not any(name.startswith("app.skills.media") for name in sys.modules)

        submit(page, "Local session prompt")
        status(page, "completed")
        expect(page.locator(".message-list")).to_contain_text("Local offline answer")
        assert len(local.calls) == 1 and not cloud.calls

        new_session(page, "gemini_only")
        submit(page, "Gemini session prompt")
        status(page, "completed")
        expect(page.locator(".message-list")).to_contain_text("Gemini offline answer")
        expect(page.locator(".message-list")).not_to_contain_text("Local offline answer")

        new_session(page, "hybrid")
        submit(page, "Hybrid session prompt")
        status(page, "completed")
        expect(page.locator(".message-list")).to_contain_text("Hybrid offline answer")
        assert len(local.calls) == 2 and len(cloud.calls) == 3

        page.get_by_role("navigation", name="Sessions").get_by_role("button", name="Local session prompt").click()
        expect(page.locator(".message-list")).to_contain_text("Local offline answer")
        expect(page.locator(".message-list")).not_to_contain_text("Hybrid offline answer")
        assert not any(name.startswith("app.skills.media") for name in sys.modules)


def test_coder_reject_reconnect_approve_and_artifact(tmp_path, studio):
    refused = "projects/demo/refused.txt"
    accepted = "projects/demo/accepted.txt"
    content = "Approved offline artifact"
    local = MockLLM([route("coder"), write_proposal(refused, "Do not write"),
                     route("coder"), write_proposal(accepted, content)])
    with live_backend(tmp_path, ModelRouter(local=local)) as backend, page_for(studio, backend) as page:
        connect(page, backend)
        submit(page, "Reject this file")
        status(page, "awaiting approval")
        expect(page.get_by_role("region", name="Pending action")).to_contain_text(refused)
        assert not (backend.workspace / refused).exists()
        page.get_by_role("button", name="Reject action").click()
        status(page, "rejected")
        assert not (backend.workspace / refused).exists()

        new_session(page)
        submit(page, "Approve this file")
        status(page, "awaiting approval")
        expect(page.get_by_role("region", name="Pending action")).to_contain_text(content)
        thread = page.locator(".thread-meta code").inner_text()
        assert not (backend.workspace / accepted).exists()
        # Reload drops the in-memory credential and socket; restore must come from SQLite.
        page.reload()
        connect(page, backend)
        page.get_by_label("Thread ID to restore").fill(thread)
        page.get_by_role("button", name="Restore session").click()
        status(page, "awaiting approval")
        expect(page.get_by_role("region", name="Pending action")).to_contain_text(content)
        approve = page.get_by_role("button", name="Approve action")
        expect(approve).to_be_enabled(timeout=15_000)
        page.get_by_role("button", name="Review proposed diff").click()
        expect(page.get_by_role("dialog", name="File preview")).to_be_visible()
        page.get_by_role("button", name="Close preview").click()
        approve.click()
        status(page, "completed")
        assert (backend.workspace / accepted).read_text(encoding="utf-8") == content
        assert not (backend.workspace / refused).exists()
        page.get_by_role("button", name="Preview", exact=True).click()
        expect(page.get_by_role("dialog", name="File preview")).to_be_visible()
        page.get_by_role("button", name="Close preview").click()
        with page.expect_download() as info:
            page.get_by_role("button", name="Download", exact=True).click()
        assert info.value.path().read_text(encoding="utf-8") == content
        assert len(local.calls) == 4


def test_cancel_live_provider(tmp_path, studio):
    model = BlockingMock()
    with live_backend(tmp_path, ModelRouter(local=model, timeout_seconds=90)) as backend, page_for(studio, backend) as page:
        connect(page, backend)
        submit(page, "Cancel an active run")
        assert model.entered.wait(10), "Mock provider never started"
        page.get_by_role("button", name="Cancel run").click()
        status(page, "cancelled")
        assert model.cancelled.wait(5), "Provider task was not cancelled"
        assert not list((backend.workspace / "projects/demo").iterdir())
