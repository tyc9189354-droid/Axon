"""Packaged frontend with a test-only Tauri IPC stub and real authenticated API.

Uses a temporary identity directory and never contacts a remote SSH/GitHub host
or opens the system settings. The Tauri stub is injected in the browser harness
only; production code has no browser-accessible native-mode bypass.
"""
from contextlib import contextmanager
import json
import re
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect
import uvicorn

from app.main import create_app
from app.models.router import ModelRouter, MockLLM
from e2e.harness import Backend, route
from e2e.test_studio import studio
from ssh_tests.test_ssh_api import make_host_key


@contextmanager
def native_backend(tmp_path, router=None):
    tmp_path = tmp_path.resolve()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    token = secrets.token_urlsafe(32)
    app = create_app(
        router=router or ModelRouter(local=MockLLM([route(answer="Unexpected model call.")])),
        workspace_root=workspace,
        session_token=token,
        ssh_setup_root=tmp_path / "identities",
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, lifespan="on")
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("Isolated native API did not start")
            time.sleep(0.02)
        yield Backend(f"http://127.0.0.1:{listener.getsockname()[1]}", token, workspace)
    finally:
        server.should_exit = True
        thread.join(15)
        listener.close()
        if thread.is_alive():
            server.force_exit = True
            raise RuntimeError("Isolated native API did not stop")


@contextmanager
def native_page(studio, backend):
    browser, origin = studio
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    context.set_default_timeout(20_000)
    allowed = {urlsplit(origin).netloc, urlsplit(backend.base).netloc}
    context.route("**/*", lambda request: request.continue_()
                  if urlsplit(request.request.url).netloc in allowed else request.abort())
    # Match @tauri-apps/api/core's actual isTauri()/invoke contract. Only the
    # existing backend IPC can succeed and credentials are used just in memory.
    config = json.dumps({"base_url": backend.base, "session_token": backend.token})
    context.add_init_script(script=f"""
      globalThis.isTauri = true;
      window.__TAURI_INTERNALS__ = {{
        invoke: async function(command) {{
          if (command !== 'backend_connection') throw new Error('Unexpected test IPC');
          return {config};
        }}
      }};
    """)
    page = context.new_page()
    try:
        page.goto(origin)
        yield page
    finally:
        context.close()


def get_ssh_status(backend):
    result = httpx.get(
        backend.base + "/api/ssh/status", headers={"Authorization": f"Bearer {backend.token}"},
        trust_env=False, timeout=10,
    )
    assert result.status_code == 200
    return result.json()


def test_native_first_run_auto_initializes_github_opt_in_profile_persistence(tmp_path, studio):
    key, fingerprint = make_host_key()
    with native_backend(tmp_path) as backend, native_page(studio, backend) as page:
        observed = []
        page.on("request", lambda request: observed.append(request.post_data_json)
                if request.url.endswith("/api/ssh/action") and request.method == "POST" else None)
        dialog = page.get_by_role("dialog", name="SSH setup", exact=True)
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role("textbox", name="Remote public key", exact=True)).to_have_value(re.compile(r"^ssh-ed25519 "), timeout=30_000)
        result = get_ssh_status(backend)
        assert result["initialized"] and not result["completed"]
        assert result["remote_public_key"].startswith("ssh-ed25519 ")
        assert result["github_public_key"] is None
        remote_key = result["remote_public_key"]

        # GitHub remains optional and not selected. Save an administrator-
        # supplied test fingerprint; no DNS, external host or network test.
        expect(dialog.get_by_role("button", name="Generate GitHub key", exact=True)).to_be_visible()
        dialog.get_by_role("textbox", name="Remote host", exact=True).fill("host.invalid")
        dialog.get_by_role("textbox", name="Remote username", exact=True).fill("axonuser")
        dialog.get_by_role("spinbutton", name="SSH port", exact=True).fill("2222")
        dialog.get_by_role("textbox", name="Server Ed25519 public key", exact=True).fill(key)
        dialog.get_by_role("textbox", name="Verified SHA256 fingerprint", exact=True).fill(fingerprint)
        dialog.get_by_role("button", name="Save remote profile", exact=True).click()
        # Wait for the response to reach the browser, pumping Playwright's
        # request events, before retrieving the actual persisted state.
        expect(dialog.get_by_role("button", name="Test saved remote connection", exact=True)).to_be_visible(timeout=30_000)
        profile = get_ssh_status(backend)["remote_profile"]
        assert profile == {"host": "host.invalid", "user": "axonuser", "port": 2222, "fingerprint": fingerprint}
        expect(dialog.get_by_role("button", name="Open system settings", exact=True)).to_be_visible()
        expect(dialog.get_by_role("button", name="Test saved remote connection", exact=True)).to_be_visible()
        assert page.evaluate("token => !document.documentElement.outerHTML.includes(token)", backend.token)
        assert "BEGIN OPENSSH PRIVATE KEY" not in page.locator("body").inner_text()

        dialog.get_by_role("button", name="Finish setup", exact=True).click()
        expect(dialog).to_have_count(0)
        status = get_ssh_status(backend)
        assert status["completed"] and status["github_public_key"] is None
        assert status["remote_public_key"] == remote_key

        page.reload()
        expect(page.get_by_role("button", name="Connected", exact=True)).to_be_visible()
        reopen = page.get_by_role("button", name="SSH setup", exact=True)
        expect(reopen).to_be_visible()
        expect(dialog).to_have_count(0)
        reopen.click()
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role("textbox", name="Remote host", exact=True)).to_have_value("host.invalid")
        expect(dialog.get_by_role("textbox", name="Remote username", exact=True)).to_have_value("axonuser")
        assert get_ssh_status(backend)["remote_public_key"] == remote_key
        assert get_ssh_status(backend)["github_public_key"] is None
        # Verify the browser never invoked opt-in keygen, network testing or OS settings.
        assert not any(x["action"] in {
            "enable_github", "test_github", "test_remote", "open_github", "open_server_settings"
        } for x in observed)

        # After initially declining GitHub, a later explicit user selection
        # creates its own identity without initiating a GitHub network test.
        dialog.get_by_role("button", name="Generate GitHub key", exact=True).click()
        expect(dialog.get_by_role("textbox", name="GitHub public key", exact=True)).to_have_value(re.compile(r"^ssh-ed25519 "), timeout=30_000)
        opted_in = get_ssh_status(backend)
        assert opted_in["remote_public_key"] == remote_key
        assert opted_in["github_public_key"].split()[1] != remote_key.split()[1]
        assert sum(x["action"] == "enable_github" for x in observed) == 1
        assert not any(x["action"] in {"test_github", "test_remote", "open_github", "open_server_settings"} for x in observed)
