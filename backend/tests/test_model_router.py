import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.config import (
    CapabilityError, CapabilityProfile, ContextLimitError, EscalationDenied,
    MockLLM, ModelReply, ModelRouter, ModelRouterError, ModelTimeoutError,
    ProviderUnavailable, RateLimitError, Settings, build_model_router,
    compact_messages, estimated_tokens, validate_local_url,
)

PROMPT = [{"role": "user", "content": "Plan this task"}]


class ManualClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class HttpRateLimited(Exception):
    status_code = 429


class RouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_mode_policy_all_roles(self):
        local = MockLLM("local", model="local-mock")
        gemini = MockLLM("gemini", model="cloud-mock")
        router = ModelRouter(local=local, gemini=gemini)
        for role in ("supervisor", "reader", "coder", "skill"):
            with self.subTest(role=role):
                self.assertEqual((await router.complete(PROMPT, mode="local_only", role=role)).content, "local")
                self.assertEqual((await router.complete(PROMPT, mode="gemini_only", role=role)).content, "gemini")
                expected = "gemini" if role == "supervisor" else "local"
                self.assertEqual((await router.complete(PROMPT, mode="hybrid", role=role)).content, expected)
        self.assertEqual(len(local.calls), 7)
        self.assertEqual(len(gemini.calls), 5)

    async def test_missing_provider_stays_closed(self):
        local = MockLLM("local")
        gemini = MockLLM("gemini")
        with self.assertRaises(ProviderUnavailable):
            await ModelRouter(local=local).complete(PROMPT, mode="hybrid", role="supervisor")
        with self.assertRaises(ProviderUnavailable):
            await ModelRouter(gemini=gemini).complete(PROMPT, mode="local_only", role="supervisor")
        self.assertFalse(local.calls)
        self.assertFalse(gemini.calls)

    async def test_coder_does_not_escalate_implicitly_on_error(self):
        local = MockLLM([HttpRateLimited("provider may echo a secret")])
        gemini = MockLLM("gemini")
        with self.assertRaises(RateLimitError):
            await ModelRouter(local, gemini).complete(PROMPT, mode="hybrid", role="coder", coder_retry_count=2)
        self.assertEqual(len(local.calls), 1)
        self.assertFalse(gemini.calls)

    async def test_escalation_uses_only_dedicated_bounded_context(self):
        local = MockLLM("local")
        gemini = MockLLM("gemini")
        pro = MockLLM("fix", model="pro")
        router = ModelRouter(local, gemini, escalation=pro)
        historical = [{"role": "user", "content": "PRIVATE LOCAL CONVERSATION"}]
        diagnostic = [{"role": "user", "content": "Fix bounded error: incorrect return type"}]
        result = await router.complete(
            historical, mode="hybrid", role="coder", coder_retry_count=2,
            allow_cloud_escalation=True, escalation_messages=diagnostic,
        )
        self.assertEqual(pro.calls, [diagnostic])
        self.assertEqual(result.content, "fix")
        self.assertTrue(result.switched)
        self.assertFalse(local.calls)
        self.assertFalse(gemini.calls)

    async def test_escalation_denies_wrong_mode_role_count_and_sensitive_context(self):
        provider = MockLLM("no")
        router = ModelRouter(provider, provider, sensitive_values=["private-key-12345"])
        good = [{"role": "user", "content": "Diagnostic"}]
        checks = [
            {"mode": "local_only", "role": "coder", "coder_retry_count": 2, "allow_cloud_escalation": True, "escalation_messages": good},
            {"mode": "gemini_only", "role": "coder", "coder_retry_count": 2, "allow_cloud_escalation": True, "escalation_messages": good},
            {"mode": "hybrid", "role": "reader", "coder_retry_count": 2, "allow_cloud_escalation": True, "escalation_messages": good},
            {"mode": "hybrid", "role": "coder", "coder_retry_count": 1, "allow_cloud_escalation": True, "escalation_messages": good},
            {"mode": "hybrid", "role": "coder", "coder_retry_count": 2, "allow_cloud_escalation": False, "escalation_messages": good},
            {"mode": "hybrid", "role": "coder", "coder_retry_count": 2, "allow_cloud_escalation": True, "escalation_messages": None},
        ]
        for message in (
            [{"role": "user", "content": "X" * 2001}],
            [{"role": "user", "content": "Bearer fake-secret"}],
            [{"role": "user", "content": "api_key=private-value"}],
            [{"role": "user", "content": "private-key-12345"}],
            [{"role": "system", "content": "not a diagnostic"}],
            good + good,
        ):
            checks.append({"mode": "hybrid", "role": "coder", "coder_retry_count": 2, "allow_cloud_escalation": True, "escalation_messages": message})
        for kwargs in checks:
            with self.subTest(mode=kwargs["mode"], role=kwargs["role"]):
                with self.assertRaises(EscalationDenied):
                    await router.complete(PROMPT, **kwargs)
        self.assertFalse(provider.calls)

    async def test_429_cooldown_and_recovery(self):
        clock = ManualClock()
        local = MockLLM([HttpRateLimited("secret"), "recovered"])
        router = ModelRouter(local, clock=clock, cooldown_seconds=5)
        with self.assertRaises(RateLimitError) as e:
            await router.complete(PROMPT, mode="local_only", role="coder")
        self.assertNotIn("secret", str(e.exception))
        for _ in range(3):
            with self.assertRaises(ProviderUnavailable):
                await router.complete(PROMPT, mode="local_only", role="coder")
        self.assertEqual(len(local.calls), 1)
        clock.now += 5
        result = await router.complete(PROMPT, mode="local_only", role="coder")
        self.assertEqual(result.content, "recovered")
        self.assertEqual(len(local.calls), 2)

    async def test_real_async_timeout_starts_cooldown(self):
        class SlowMock(MockLLM):
            def __init__(self):
                super().__init__("slow")
                self.invocations = 0
            async def complete(self, messages):
                self.invocations += 1
                await asyncio.sleep(60)
                return await super().complete(messages)

        local = SlowMock()
        router = ModelRouter(local, timeout_seconds=0.02, cooldown_seconds=10)
        with self.assertRaises(ModelTimeoutError):
            await router.complete(PROMPT, mode="local_only", role="supervisor")
        with self.assertRaises(ProviderUnavailable):
            await router.complete(PROMPT, mode="local_only", role="supervisor")
        self.assertEqual(local.invocations, 1)

    async def test_provider_exception_is_sanitized(self):
        provider = MockLLM([RuntimeError("https://key@host:1234/?token=never-show")])
        with self.assertRaises(ProviderUnavailable) as error:
            await ModelRouter(local=provider).complete(PROMPT, mode="local_only", role="supervisor")
        self.assertEqual(str(error.exception), "Model provider request failed")

    async def test_fallback_compacts_history_deterministically(self):
        primary = MockLLM([HttpRateLimited("cooldown")], profile=CapabilityProfile(2000, True))
        fallback = MockLLM("fallback", profile=CapabilityProfile(180, True))
        cloud = MockLLM("cloud")
        original = [
            {"role": "system", "content": "Core routing rules"},
            {"role": "user", "content": "Old " * 100},
            {"role": "assistant", "content": "Old answer"},
            {"role": "user", "content": "Current task"},
        ]
        router = ModelRouter(primary, cloud, local_fallback=fallback)
        reply = await router.complete(original, mode="hybrid", role="reader")
        self.assertEqual(reply.content, "fallback")
        self.assertTrue(reply.switched)
        self.assertTrue(reply.compacted)
        self.assertEqual(fallback.calls, [[original[0], original[-1]]])
        self.assertEqual(primary.calls, [original])
        self.assertEqual(len(original), 4)
        self.assertFalse(cloud.calls)
        self.assertLessEqual(estimated_tokens(fallback.calls[0]), fallback.profile.input_budget)

    async def test_capability_fallback_and_fail_closed(self):
        primary = MockLLM("primary", profile=CapabilityProfile(16000, False))
        fallback = MockLLM("fallback", profile=CapabilityProfile(16000, True))
        cloud = MockLLM("cloud", profile=CapabilityProfile(16000, True))
        router = ModelRouter(primary, cloud, local_fallback=fallback)
        reply = await router.complete(PROMPT, mode="local_only", role="coder", requires_tools=True)
        self.assertTrue(reply.switched)
        self.assertEqual(reply.content, "fallback")
        self.assertFalse(primary.calls)
        self.assertFalse(cloud.calls)
        with self.assertRaises(CapabilityError):
            await ModelRouter(primary, cloud).complete(PROMPT, mode="local_only", role="coder", requires_tools=True)

    async def test_latest_context_never_truncated(self):
        model = MockLLM("ok", profile=CapabilityProfile(80))
        with self.assertRaises(ContextLimitError):
            await ModelRouter(model).complete(
                [{"role": "system", "content": "X" * 100}], mode="local_only", role="coder"
            )
        self.assertFalse(model.calls)

    async def test_invalid_messages_rejected(self):
        provider = MockLLM("ok")
        for promoted in ([], [{"role": "tool", "content": "data"}], [{"role": "user", "content": {"raw": "data"}}]):
            with self.assertRaises(ModelRouterError):
                await ModelRouter(provider).complete(promoted, mode="local_only", role="reader")
        self.assertFalse(provider.calls)

    async def test_usage_metadata_passthrough(self):
        provider = MockLLM([ModelReply("result", input_tokens=12, output_tokens=5)])
        reply = await ModelRouter(provider).complete(PROMPT, mode="local_only", role="reader")
        self.assertEqual((reply.input_tokens, reply.output_tokens), (12, 5))


class ConfigTests(unittest.TestCase):
    def test_local_url_allowlist_and_normalization(self):
        for source, expected in (
            ("http://localhost:11434/v1/", "http://127.0.0.1:11434/v1"),
            ("https://192.168.1.10:8443/v1", "https://192.168.1.10:8443/v1"),
            ("http://[::1]:1234/v1", "http://[::1]:1234/v1"),
            ("http://[fd42::10]/v1", "http://[fd42::10]/v1"),
        ):
            with self.subTest(source=source):
                self.assertEqual(validate_local_url(source), expected)
        rejected = [
            "http://example.com/v1", "http://127.0.0.1.evil.com", "http://8.8.8.8",
            "file:///tmp/socket", "http://user:password@127.0.0.1/v1",
            "http://localhost:0", "http://169.254.169.254", "http://[fe80::1]",
            "http://0.0.0.0", "http://[::]", "http://127.0.0.1/v1?token=x",
            "http://127.0.0.1/#x", "http://127.0.0.1/../v1", "http://127.0.0.1/%2e%2e",
            "http://127.0.0.1\\evil.com", "http://127.0.0.1\n@evil.com",
        ]
        for source in rejected:
            with self.subTest(source=source):
                with self.assertRaises(ValueError) as error:
                    validate_local_url(source)
                self.assertNotIn("password@", str(error.exception))

    def test_build_no_probe_or_implicit_mock(self):
        settings = Settings.from_env({
            "LOCAL_LLM_BASE_URL": "http://localhost:11434/v1",
            "LOCAL_LLM_MODEL": "local",
            "LOCAL_LLM_API_KEY": "local-test-credential",
            "GEMINI_API_KEY": "cloud-test-credential",
            "LOCAL_LLM_FALLBACK_MODEL": "smaller",
            "LOCAL_LLM_SUPPORTS_TOOLS": "true",
        })
        self.assertNotIn("local-test-credential", repr(settings))
        self.assertNotIn("cloud-test-credential", repr(settings))
        router = build_model_router(settings)
        self.assertNotIsInstance(router.local, MockLLM)
        self.assertNotIsInstance(router.gemini, MockLLM)
        self.assertTrue(router.local.profile.supports_tools)
        self.assertEqual(router.local_fallback.model, "smaller")
        self.assertEqual(router.availability(), {"local_llm": "configured_not_probed", "gemini": "configured_not_probed"})
        self.assertEqual(build_model_router(Settings()).availability(), {"local_llm": "not_configured", "gemini": "not_configured"})

    def test_build_does_not_import_provider_sdks(self):
        code = """
import sys
from app.config import Settings, build_model_router
router = build_model_router(Settings(local_base_url='http://localhost:1234/v1', local_model='local', gemini_api_key='not-used'))
assert 'langchain_openai' not in sys.modules
assert 'langchain_google_genai' not in sys.modules
"""
        result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_config_numbers(self):
        for env in (
            {"MODEL_TIMEOUT_SECONDS": "nan"},
            {"MODEL_TIMEOUT_SECONDS": "-1"},
            {"LOCAL_LLM_MAX_CONTEXT": "10"},
            {"LOCAL_LLM_SUPPORTS_TOOLS": "typo"},
        ):
            with self.subTest(env=env):
                with self.assertRaises(ValueError):
                    Settings.from_env(env)

    def test_compaction_allows_latest_system_and_keeps_full_turns(self):
        messages = [
            {"role": "system", "content": "Pinned instructions"},
            {"role": "user", "content": "Older" * 60},
            {"role": "assistant", "content": "Old reply"},
            {"role": "user", "content": "Recent"},
            {"role": "assistant", "content": "Recent reply"},
            {"role": "user", "content": "Latest"},
        ]
        condensed, compacted = compact_messages(messages, CapabilityProfile(200))
        self.assertTrue(compacted)
        self.assertEqual(condensed, [messages[0], *messages[-3:]])


@contextmanager
def local_openai_server(*, status=200):
    """Loopback-only test server; no external connection or cloud token."""
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, dict(self.headers), payload))
            if status == 302:
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/redirected")
                self.end_headers()
                return
            body = json.dumps({
                "id": "offline", "object": "chat.completion", "created": 1, "model": "offline",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "offline answer"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8},
            }).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_local_adapter_loopback_only(self):
        with local_openai_server() as (endpoint, requests):
            router = build_model_router(Settings(
                local_base_url=endpoint, local_model="offline", local_api_key="loopback-test-key",
            ))
            with patch.dict("os.environ", {"OPENAI_API_KEY": "do-not-use", "OPENAI_ORG_ID": "external-org"}):
                reply = await router.complete(PROMPT, mode="local_only", role="supervisor")
            self.assertEqual(reply.content, "offline answer")
            self.assertEqual(reply.provider, "local")
            self.assertEqual(reply.input_tokens, 6)
            self.assertEqual(len(requests), 1)
            path, headers, payload = requests[0]
            self.assertEqual(path, "/v1/chat/completions")
            headers = {k.lower(): v for k, v in headers.items()}
            self.assertEqual(headers["authorization"], "Bearer loopback-test-key")
            self.assertNotIn("openai-organization", headers)
            self.assertEqual(payload["messages"], PROMPT)

    async def test_local_adapter_never_follows_redirect(self):
        with local_openai_server(status=302) as (endpoint, requests):
            router = build_model_router(Settings(local_base_url=endpoint, local_model="offline"))
            with self.assertRaises(ProviderUnavailable):
                await router.complete(PROMPT, mode="local_only", role="coder")
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0][0], "/v1/chat/completions")

    async def test_actual_local_adapter_no_sdk_retry_on_429(self):
        with local_openai_server(status=429) as (endpoint, requests):
            router = build_model_router(Settings(local_base_url=endpoint, local_model="offline"))
            with self.assertRaises(RateLimitError):
                await router.complete(PROMPT, mode="local_only", role="coder")
            with self.assertRaises(ProviderUnavailable):
                await router.complete(PROMPT, mode="local_only", role="coder")
            self.assertEqual(len(requests), 1)

    async def test_gemini_adapter_with_fake_client_never_calls_cloud(self):
        sdk_model = MagicMock()
        sdk_model.ainvoke = AsyncMock(return_value=MagicMock(content="cloud mocked", usage_metadata={"input_tokens": 4, "output_tokens": 3}))
        sdk_model.client.aio.aclose = AsyncMock()
        with patch("langchain_google_genai.ChatGoogleGenerativeAI", return_value=sdk_model) as factory:
            router = build_model_router(Settings(gemini_api_key="fake-offline-key"))
            factory.assert_not_called()
            reply = await router.complete(PROMPT, mode="gemini_only", role="supervisor")
            self.assertEqual(reply.content, "cloud mocked")
            self.assertEqual(reply.provider, "gemini")
            self.assertEqual(reply.output_tokens, 3)
            self.assertEqual(factory.call_args.kwargs["base_url"], "https://generativelanguage.googleapis.com")
            self.assertFalse(factory.call_args.kwargs["vertexai"])
            self.assertEqual(factory.call_args.kwargs["max_retries"], 0)
            sdk_model.ainvoke.assert_awaited_once_with([("user", "Plan this task")])
            sdk_model.client.aio.aclose.assert_awaited_once()
            sdk_model.client.close.assert_called_once()
