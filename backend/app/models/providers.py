"""Lazy LangChain adapters. No provider client or trace is started on import."""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Sequence
from urllib.parse import urlsplit, urlunsplit

from app.models.router import CapabilityProfile, Message, ModelReply, ProviderUnavailable

_LAN_NETWORKS = tuple(ipaddress.ip_network(value) for value in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7",
))


def validate_local_url(value: str) -> str:
    """Accept literal loopback/RFC1918/ULA IPs, and pin localhost to loopback.

    An operator must explicitly trust the configured private-LAN host. No
    DNS hostnames, redirects, credentials, proxy environment, link-local or
    public addresses are accepted by the local adapter.
    """
    error = "LOCAL_LLM_BASE_URL must be an HTTP(S) loopback or trusted private IP URL"
    if not isinstance(value, str) or not value or any(c.isspace() or ord(c) < 32 for c in value):
        raise ValueError(error)
    try:
        parsed = urlsplit(value)
        port = parsed.port
        host = parsed.hostname
        if (
            parsed.scheme not in ("http", "https") or not host
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or "?" in value or "#" in value
            or "\\" in value or "%" in value
            or not re.fullmatch(r"[A-Za-z0-9/_.-]*", parsed.path)
            or any(p in (".", "..") for p in parsed.path.split("/"))
            or port == 0
        ):
            raise ValueError(error)
        address = ipaddress.ip_address("127.0.0.1" if host == "localhost" else host)
        if not any(address.version == net.version and address in net for net in _LAN_NETWORKS):
            raise ValueError(error)
    except ValueError:
        raise ValueError(error) from None
    authority = f"[{address}]" if address.version == 6 else str(address)
    if port is not None:
        authority += f":{port}"
    return urlunsplit((parsed.scheme, authority, parsed.path.rstrip("/"), "", ""))


def _result(message: object, provider: str, model: str) -> ModelReply:
    value = getattr(message, "content", None)
    if isinstance(value, list):
        text = []
        for block in value:
            if isinstance(block, str):
                text.append(block)
            elif isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                text.append(block["text"])
        value = "".join(text)
    if not isinstance(value, str) or not value.strip():
        raise ProviderUnavailable("Provider returned no textual completion")
    usage = getattr(message, "usage_metadata", None) or {}
    def count(key: str) -> int | None:
        n = usage.get(key)
        return n if type(n) is int and n >= 0 else None
    return ModelReply(
        content=value, provider=provider, model=model,
        input_tokens=count("input_tokens"), output_tokens=count("output_tokens"),
    )


def _strip_untrusted_headers(request: object, allowed_secret: str) -> None:
    # SDKs may inherit OpenAI org/project or LangSmith gateway environment
    # metadata. Do not forward unrelated provider credentials to a LAN host.
    headers = request.headers
    for key in list(headers):
        lowered = key.lower()
        if lowered in ("openai-organization", "openai-project", "api-key", "x-api-key") or lowered.startswith(
            ("x-langsmith-", "x-google-", "x-goog-")
        ):
            del headers[key]
    # Overwrite authorization even if a third-party library provided another
    # value. The only accepted token is Axon's dedicated local endpoint key.
    headers["Authorization"] = f"Bearer {allowed_secret}"


class LocalProvider:
    provider = "local"

    def __init__(
        self, *, endpoint: str, model: str, api_key: str | None,
        profile: CapabilityProfile, timeout_seconds: float,
    ) -> None:
        self.endpoint = validate_local_url(endpoint)
        self.model = model
        self.profile = profile
        self.timeout_seconds = timeout_seconds
        self._key = api_key or "not-required"

    async def complete(self, messages: Sequence[Message]) -> ModelReply:
        import httpx
        from langchain_openai import ChatOpenAI
        from langsmith import tracing_context

        expected = httpx.URL(self.endpoint)

        def check_request(request: httpx.Request) -> None:
            if (
                request.url.scheme != expected.scheme or request.url.host != expected.host
                or request.url.port != expected.port or request.url.userinfo
            ):
                raise ProviderUnavailable("Local model request attempted an untrusted endpoint")
            _strip_untrusted_headers(request, self._key)

        async def check_async_request(request: httpx.Request) -> None:
            check_request(request)

        # Disable proxy env and redirects, and independently constrain requests
        # to the exact validated origin. Close both SDK transports per call.
        with httpx.Client(
            trust_env=False, follow_redirects=False, timeout=self.timeout_seconds,
            event_hooks={"request": [check_request]},
        ) as sync_client:
            async with httpx.AsyncClient(
                trust_env=False, follow_redirects=False, timeout=self.timeout_seconds,
                event_hooks={"request": [check_async_request]},
            ) as async_client:
                with tracing_context(enabled=False):
                    model = ChatOpenAI(
                        model=self.model, base_url=self.endpoint, api_key=self._key,
                        timeout=self.timeout_seconds, max_retries=0,
                        max_tokens=self.profile.max_output_tokens,
                        http_client=sync_client, http_async_client=async_client,
                        openai_proxy="", use_responses_api=False,
                    )
                    answer = await model.ainvoke([(m["role"], m["content"]) for m in messages])
        return _result(answer, self.provider, self.model)


class GeminiProvider:
    provider = "gemini"

    def __init__(
        self, *, model: str, api_key: str, profile: CapabilityProfile,
        timeout_seconds: float,
    ) -> None:
        if not api_key:
            raise ValueError("Gemini API key is required")
        self.model = model
        self.profile = profile
        self.timeout_seconds = timeout_seconds
        self._key = api_key

    async def complete(self, messages: Sequence[Message]) -> ModelReply:
        from langchain_google_genai import ChatGoogleGenerativeAI
        from langsmith import tracing_context

        with tracing_context(enabled=False):
            model = ChatGoogleGenerativeAI(
                model=self.model, api_key=self._key, vertexai=False,
                base_url="https://generativelanguage.googleapis.com",
                max_retries=0, timeout=self.timeout_seconds,
                max_output_tokens=self.profile.max_output_tokens,
                use_interactions_api=False,
                client_args={"trust_env": False, "follow_redirects": False},
            )
            try:
                answer = await model.ainvoke(
                    [(m["role"], m["content"]) for m in messages]
                )
            finally:
                # The Google SDK exposes both sync and async transports.
                # Cleanup occurs per request, including failure or cancellation.
                client = model.client
                if client is not None:
                    try:
                        await client.aio.aclose()
                    finally:
                        client.close()
        return _result(answer, self.provider, self.model)
