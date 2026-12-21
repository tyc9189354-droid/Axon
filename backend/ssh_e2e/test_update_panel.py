"""Real renderer against a local backend and test-only updater IPC.

No updater URL, actual signed installer, OS keychain or network service is used.
Rust separately owns signature, target and local-window IPC validation.
"""
from contextlib import contextmanager
import json
from urllib.parse import urlsplit

from playwright.sync_api import expect

from app.models.router import ModelRouter, MockLLM
from e2e.harness import route, write_proposal
from e2e.test_studio import studio, status, submit
from ssh_e2e.test_ssh_onboarding import native_backend


@contextmanager
def update_page(studio, backend, *, signed=True):
    browser, origin = studio
    context = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="en-US")
    context.set_default_timeout(20_000)
    allowed = {urlsplit(origin).netloc, urlsplit(backend.base).netloc}
    context.route("**/*", lambda request: request.continue_()
                  if urlsplit(request.request.url).netloc in allowed else request.abort())
    config = json.dumps({"base_url": backend.base, "session_token": backend.token})
    enabled = json.dumps(signed)
    context.add_init_script(script=f"""
        globalThis.isTauri = true;
        globalThis.updateCalls = [];
        window.__TAURI_INTERNALS__ = {{
            invoke: async (command, args) => {{
                if (command === 'backend_connection') return {config};
                globalThis.updateCalls.push({{command, args}});
                if (command === 'update_status') return {{
                    enabled: {enabled}, current_version: '0.1.0', version: null
                }};
                if (command === 'check_update') return {{
                    enabled: {enabled}, current_version: '0.1.0',
                    version: {enabled} ? '0.2.0' : null
                }};
                if (command === 'update_progress') return {{
                    phase: 'downloading', received: 20, total: 100
                }};
                if (command === 'install_update') throw 'Download or signature verification failed.';
                throw new Error('Unexpected test IPC');
            }}
        }};
    """)
    page = context.new_page()
    try:
        page.goto(origin)
        onboarding = page.get_by_role("dialog", name="SSH setup", exact=True)
        onboarding.get_by_role("button", name="Finish setup", exact=True).click()
        # The finish action is asynchronous. Until React removes the modal,
        # the rest of the native page is inert; Playwright fill may otherwise
        # return without sending an input event to the task composer.
        expect(onboarding).to_have_count(0, timeout=30_000)
        expect(page.get_by_role("button", name="Connected", exact=True)).to_be_visible()
        yield page
    finally:
        context.close()


def commands(page, command):
    return page.evaluate("(name) => globalThis.updateCalls.filter(c => c.command === name)", command)


def test_signed_startup_notice_and_persisted_opt_out(tmp_path, studio):
    with native_backend(tmp_path) as backend, update_page(studio, backend) as page:
        notice = page.get_by_role("button", name="Update available: 0.2.0", exact=True)
        expect(notice).to_be_visible()
        assert len(commands(page, "update_status")) == 1
        assert len(commands(page, "check_update")) == 1
        assert not commands(page, "install_update")
        dialog = page.get_by_role("dialog", name="Axon updates", exact=True)
        expect(dialog).to_have_count(0)  # no intrusive startup modal or installation
        notice.click()
        expect(dialog.get_by_text("Installed version: 0.1.0", exact=True)).to_be_visible()
        checkbox = dialog.get_by_label("Automatically check for updates when Axon starts")
        expect(checkbox).to_be_checked()
        checkbox.uncheck()
        dialog.get_by_role("button", name="Close", exact=True).click()
        page.reload()
        # The fresh native build identity arrives without a release request.
        page.get_by_role("button", name="Updates", exact=True).click()
        expect(dialog.get_by_text("Updates have not been checked yet.", exact=True)).to_be_visible()
        expect(checkbox).not_to_be_checked()
        assert len(commands(page, "update_status")) == 1
        assert not commands(page, "check_update")
        expect(dialog.get_by_role("button", name="Install update", exact=True)).to_be_disabled()
        dialog.get_by_role("button", name="Check for updates", exact=True).click()
        expect(dialog.get_by_text("A new version is available: 0.2.0", exact=True)).to_be_visible()
        assert len(commands(page, "check_update")) == 1
        # Declining confirmation cannot trigger a download.
        page.once("dialog", lambda d: d.dismiss())
        install = dialog.get_by_role("button", name="Install update", exact=True)
        install.click()
        assert not commands(page, "install_update")
        page.once("dialog", lambda d: d.accept())
        install.click()
        expect(dialog.get_by_role("alert")).to_contain_text("Update download or verification failed")
        assert commands(page, "install_update") == [{"command": "install_update", "args": {"version": "0.2.0"}}]
        # Failed one-use updates must be checked again.
        expect(install).to_be_disabled()
        expect(dialog.get_by_role("button", name="Check for updates")).to_be_enabled()


def test_unsigned_preview_never_calls_update_check(tmp_path, studio):
    with native_backend(tmp_path) as backend, update_page(studio, backend, signed=False) as page:
        page.get_by_role("button", name="Updates", exact=True).click()
        dialog = page.get_by_role("dialog", name="Axon updates", exact=True)
        expect(dialog.get_by_text("Installed version: 0.1.0", exact=True)).to_be_visible()
        expect(dialog.get_by_text("This is an unsigned preview.", exact=False)).to_be_visible()
        expect(dialog.get_by_role("button", name="Check for updates")).to_be_disabled()
        expect(dialog.get_by_role("button", name="Install update")).to_be_disabled()
        assert len(commands(page, "update_status")) == 1
        assert not commands(page, "check_update")
        assert not commands(page, "install_update")


def test_update_disabled_when_approval_pending(tmp_path, studio):
    local = MockLLM([route("coder"), write_proposal("projects/demo/test-update.txt", "fixture")])
    with native_backend(tmp_path, ModelRouter(local=local)) as backend, update_page(studio, backend) as page:
        expect(page.get_by_role("button", name="Connected", exact=True)).to_be_visible()
        (backend.workspace / "projects/demo").mkdir(parents=True)
        submit(page, "Propose a test file")
        status(page, "awaiting approval")
        page.get_by_role("button", name="Update available: 0.2.0", exact=True).click()
        dialog = page.get_by_role("dialog", name="Axon updates", exact=True)
        expect(dialog.get_by_text("Finish active tasks first.", exact=True)).to_be_visible()
        expect(dialog.get_by_role("button", name="Install update", exact=True)).to_be_disabled()
        assert not commands(page, "install_update")
        assert not (backend.workspace / "projects/demo/test-update.txt").exists()
        dialog.get_by_role("button", name="Close", exact=True).click()
        page.get_by_role("button", name="Reject action").click()
        status(page, "rejected")
        page.get_by_role("button", name="Update available: 0.2.0", exact=True).click()
        expect(dialog.get_by_role("button", name="Install update", exact=True)).to_be_enabled()
