"""Production frontend integration with native IPC and a mock credential endpoint.

Backend storage and auth are separately tested by the model settings API suite.
No real vault, provider or network service is touched in this renderer test.
"""
from playwright.sync_api import expect
from ssh_e2e.test_ssh_onboarding import native_backend, native_page
from e2e.test_studio import studio


def test_model_settings_explicit_save_and_detector(tmp_path, studio):
    captured = []
    settings = dict(local_base_url=None, local_model=None, gemini_model="gemini-2.5-flash",
                    gemini_escalation_model="gemini-2.5-pro", local_api_key_configured=False,
                    gemini_api_key_configured=False)
    with native_backend(tmp_path) as backend, native_page(studio, backend) as page:
        page.get_by_role("dialog", name="SSH setup", exact=True).get_by_role("button", name="Finish setup").click()
        def mock_settings(route):
            request = route.request
            assert request.headers.get("authorization") == "Bearer " + backend.token
            if request.method == "POST":
                data = request.post_data_json
                captured.append(data)
                assert data.get("gemini_api_key") == "test-only-key"
                settings.update({k: data[k] for k in ("local_base_url", "local_model", "gemini_model", "gemini_escalation_model")})
                settings["gemini_api_key_configured"] = True
            route.fulfill(json=dict(storage_available=True, restart_required=bool(captured), settings=settings),
                          headers={"Access-Control-Allow-Origin": "http://localhost:1420"})
        def mock_detect(route):
            assert route.request.method == "POST"
            assert route.request.post_data_json == {}
            route.fulfill(json={"services":[{"id":"ollama","base_url":"http://127.0.0.1:11434/v1","reachable":True}]},
                          headers={"Access-Control-Allow-Origin": "http://localhost:1420"})
        page.route("**/api/models/settings", mock_settings)
        page.route("**/api/models/detect", mock_detect)
        page.get_by_role("button", name="Models", exact=True).click()
        modal = page.get_by_role("dialog", name="Model settings", exact=True)
        expect(modal.get_by_label("Routing model")).to_have_value("gemini-2.5-flash")
        modal.get_by_role("button", name="Detect local services").click()
        modal.get_by_role("button", name="Use endpoint").click()
        modal.get_by_label("Local model name").fill("test-model")
        modal.get_by_label("Gemini API key", exact=True).fill("test-only-key")
        assert not captured
        page.once("dialog", lambda d: d.accept())
        modal.get_by_role("button", name="Save settings").click()
        expect(modal.get_by_text("Settings saved. Restart Axon to apply changes.", exact=True)).to_be_visible()
        expect(modal.get_by_label("Gemini API key", exact=True)).to_have_value("")
        assert len(captured) == 1
        assert "test-only-key" not in page.evaluate("JSON.stringify(localStorage)")
        assert "test-only-key" not in page.locator("body").inner_text()
        modal.get_by_role("button", name="Close", exact=True).click()
        expect(modal).to_have_count(0)


def test_language_switch_persists_after_reload(tmp_path, studio):
    with native_backend(tmp_path) as backend, native_page(studio, backend) as page:
        page.get_by_role("dialog", name="SSH setup", exact=True).get_by_role("button", name="Finish setup").click()
        page.get_by_label("Language", exact=True).select_option("zh-TW")
        expect(page.get_by_label("介面語言", exact=True)).to_have_value("zh-TW")
        expect(page.get_by_label("描述任務", exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_label("介面語言", exact=True)).to_have_value("zh-TW")
        page.get_by_label("介面語言", exact=True).select_option("en")
        expect(page.get_by_label("Language", exact=True)).to_have_value("en")
        expect(page.get_by_label("Describe a task", exact=True)).to_be_visible()


def test_traditional_chinese_system_locale_default(studio):
    browser, origin = studio
    context = browser.new_context(locale="zh-TW", viewport={"width": 1440, "height": 1000})
    try:
        page = context.new_page()
        page.goto(origin)
        expect(page.get_by_label("介面語言", exact=True)).to_have_value("system")
        expect(page.get_by_label("描述任務", exact=True)).to_be_visible()
        assert page.locator("html").get_attribute("lang") == "zh-TW"
    finally:
        context.close()
