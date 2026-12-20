"""Asynchronous capability-aware model routing without implicit data egress."""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol

from app.protocol import RunMode

Message = dict[str, str]

# This catches common unredacted credential forms, not arbitrary private data.
_CREDENTIAL_LITERAL = re.compile(
    r"(?i)\bbearer\s+(?!\[redacted\]|<redacted>|\*{3})[^\s,;]+"
    r"|\b(?:[\w-]*api[_-]?key|password|access[_-]?token|session[_-]?token|client[_-]?secret)"
    r"\s*[:=]\s*[\"']?(?!\[redacted\]|<redacted>|\*{3})[^\s,;]+"
)


class ModelRouterError(RuntimeError):
    """Public error types carry fixed, non-secret diagnostic messages."""


class ProviderUnavailable(ModelRouterError):
    """No allowed, available provider could complete the request."""


class CapabilityError(ModelRouterError):
    """The selected model lacks a required capability."""


class ContextLimitError(CapabilityError):
    """Required system/latest user context cannot fit safely."""


class EscalationDenied(ModelRouterError):
    """Cloud escalation is not authorized or lacks bounded diagnostics."""


class RateLimitError(ProviderUnavailable):
    """Provider signalled HTTP 429 / resource exhaustion."""


class ModelTimeoutError(ProviderUnavailable):
    """Provider call timed out."""


@dataclass(frozen=True)
class CapabilityProfile:
    # Context window in tokens; a conservative byte estimate is used before
    # forwarding messages, with explicit allowance for a generated answer.
    max_context: int = 16_384
    supports_tools: bool = False

    def __post_init__(self) -> None:
        if type(self.max_context) is not int or self.max_context < 32:
            raise ValueError("max_context must be an integer of at least 32")
        if type(self.supports_tools) is not bool:
            raise ValueError("supports_tools must be a boolean")

    @property
    def max_output_tokens(self) -> int:
        return min(2_048, self.max_context // 4)

    @property
    def input_budget(self) -> int:
        return self.max_context - self.max_output_tokens


@dataclass(frozen=True)
class ModelReply:
    content: str
    provider: str = "mock"
    model: str = "mock"
    switched: bool = False
    compacted: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None


class ModelProvider(Protocol):
    profile: CapabilityProfile
    provider: str
    model: str

    async def complete(self, messages: Sequence[Message]) -> str | ModelReply: ...


class MockLLM:
    """Explicit deterministic offline provider; never an implicit fallback.

    A single string repeats; a response sequence is consumed in order and
    fails on exhaustion. Exceptions in the sequence simulate provider failure.
    """

    provider = "mock"

    def __init__(
        self,
        responses: str | Sequence[str | ModelReply | Exception] = "Mock response",
        *,
        model: str = "mock",
        profile: CapabilityProfile | None = None,
    ) -> None:
        self.profile = profile or CapabilityProfile(supports_tools=True)
        self.model = model
        self._repeat = responses if isinstance(responses, str) else None
        self._responses = deque() if isinstance(responses, str) else deque(responses)
        self.calls: list[list[Message]] = []

    async def complete(self, messages: Sequence[Message]) -> ModelReply:
        self.calls.append([dict(m) for m in messages])
        if self._repeat is not None:
            response = self._repeat
        elif self._responses:
            response = self._responses.popleft()
        else:
            raise ProviderUnavailable("Mock responses exhausted")
        if isinstance(response, Exception):
            raise response
        if isinstance(response, ModelReply):
            return response
        return ModelReply(content=response, provider=self.provider, model=self.model)


def normalize_messages(messages: Sequence[Mapping[str, str]]) -> list[Message]:
    if not messages:
        raise ModelRouterError("At least one text message is required")
    normalized = []
    for msg in messages:
        if (
            not isinstance(msg, Mapping)
            or set(msg) != {"role", "content"}
            or msg["role"] not in ("system", "user", "assistant")
            or not isinstance(msg["content"], str)
        ):
            raise ModelRouterError("Only system/user/assistant text messages are supported")
        normalized.append({"role": msg["role"], "content": msg["content"]})
    return normalized


def estimated_tokens(messages: Sequence[Message]) -> int:
    """Conservative UTF-8 byte estimate plus message framing overhead.

    This is not model-specific tokenization. Keep a separate answer reserve;
    adapters also set output caps. Never silently truncate current instructions.
    """
    return 2 + sum(6 + len(m["role"]) + len(m["content"].encode("utf-8")) for m in messages)


def compact_messages(messages: Sequence[Message], profile: CapabilityProfile) -> tuple[list[Message], bool]:
    """Drop oldest complete history turns, preserving all system and latest turn."""
    original = [dict(m) for m in messages]
    if estimated_tokens(original) <= profile.input_budget:
        return original, False

    latest_user = max((i for i, m in enumerate(original) if m["role"] == "user"), default=len(original) - 1)
    required = {i for i, m in enumerate(original) if m["role"] == "system" or i >= latest_user}

    def selected(indices: set[int]) -> list[Message]:
        return [m for i, m in enumerate(original) if i in indices]

    if estimated_tokens(selected(required)) > profile.input_budget:
        raise ContextLimitError("Required instructions and latest turn exceed the model context budget")

    # Add whole previous turns from newest to oldest. Never leave an isolated
    # historical assistant reply if its corresponding user message was removed.
    user_starts = [i for i, m in enumerate(original) if m["role"] == "user" and i < latest_user]
    bounds = user_starts + [latest_user]
    for start, end in reversed(list(zip(bounds, bounds[1:]))):
        proposed = required | set(range(start, end))
        if estimated_tokens(selected(proposed)) > profile.input_budget:
            break
        required = proposed
    return selected(required), True


@dataclass
class _Circuit:
    open_until: float = 0.0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def _transient_kind(exc: Exception) -> str | None:
    """Classify without surfacing SDK responses, URLs, prompts or secrets."""
    seen: set[int] = set()
    current: BaseException | None = exc
    # SDK wrappers often preserve a status-bearing underlying exception.
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, RateLimitError):
            return "rate_limit"
        if isinstance(current, (TimeoutError, ModelTimeoutError)):
            return "timeout"
        status = getattr(current, "status_code", None)
        code = getattr(current, "code", None)
        response_status = getattr(getattr(current, "response", None), "status_code", None)
        if 429 in (status, code, response_status) or type(current).__name__ in {"RateLimitError", "ResourceExhausted"}:
            return "rate_limit"
        if type(current).__name__ in {"APITimeoutError", "DeadlineExceeded", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout", "TimeoutException"}:
            return "timeout"
        current = current.__cause__ or current.__context__
    return None


class ModelRouter:
    """Explicit trust-class routing. Only a configured same-LAN fallback is automatic."""

    def __init__(
        self,
        local: ModelProvider | None = None,
        gemini: ModelProvider | None = None,
        *,
        escalation: ModelProvider | None = None,
        local_fallback: ModelProvider | None = None,
        cooldown_seconds: float = 60,
        timeout_seconds: float = 30,
        clock: Callable[[], float] = time.monotonic,
        sensitive_values: Sequence[str] = (),
    ) -> None:
        import math

        if not all(math.isfinite(v) and v > 0 for v in (cooldown_seconds, timeout_seconds)):
            raise ValueError("Provider timings must be positive and finite")
        self.local = local
        self.gemini = gemini
        self.escalation = escalation
        self.local_fallback = local_fallback
        self.cooldown_seconds = cooldown_seconds
        self.timeout_seconds = timeout_seconds
        self.clock = clock
        self._sensitive_values = tuple(v for v in sensitive_values if v)
        self._circuits = {id(provider): _Circuit() for provider in (
            local, gemini, escalation, local_fallback
        ) if provider is not None}

    def _diagnostic_messages(self, messages: Sequence[Mapping[str, str]] | None) -> list[Message]:
        try:
            value = normalize_messages(messages or [])
        except ModelRouterError:
            raise EscalationDenied("A separately supplied redacted diagnostic is required") from None
        if len(value) != 1 or value[0]["role"] != "user":
            raise EscalationDenied("Escalation accepts exactly one bounded diagnostic message")
        diagnostic = value[0]["content"]
        if (
            not diagnostic.strip()
            or len(diagnostic) > 2_000
            or _CREDENTIAL_LITERAL.search(diagnostic)
            or any(secret in diagnostic for secret in self._sensitive_values)
        ):
            raise EscalationDenied("Escalation diagnostic exceeds limits or contains possible credentials")
        return value

    async def _attempt(
        self, provider: ModelProvider, messages: Sequence[Message], *, requires_tools: bool
    ) -> ModelReply:
        if requires_tools and not provider.profile.supports_tools:
            raise CapabilityError("Model does not support tools")
        prepared, compacted = compact_messages(messages, provider.profile)
        circuit = self._circuits[id(provider)]

        # Serialize provider calls to avoid a retry stampede while a circuit is
        # open. Both queue waiting and actual inference are time-bounded.
        try:
            await asyncio.wait_for(circuit.lock.acquire(), timeout=self.timeout_seconds)
        except TimeoutError:
            raise ProviderUnavailable("Model provider is busy") from None
        try:
            if circuit.open_until > self.clock():
                raise ProviderUnavailable("Model provider is cooling down")
            try:
                response = await asyncio.wait_for(provider.complete(prepared), timeout=self.timeout_seconds)
            except Exception as exc:
                kind = _transient_kind(exc)
                if kind:
                    circuit.open_until = self.clock() + self.cooldown_seconds
                if kind == "rate_limit":
                    raise RateLimitError("Model provider rate limited; cooldown started") from None
                if kind == "timeout":
                    raise ModelTimeoutError("Model provider timed out; cooldown started") from None
                # Raw SDK failures can embed credentials and prompt text.
                raise ProviderUnavailable("Model provider request failed") from None
            circuit.open_until = 0.0
            if isinstance(response, ModelReply):
                return replace(response, compacted=response.compacted or compacted)
            if not isinstance(response, str):
                raise ProviderUnavailable("Model provider returned invalid response")
            return ModelReply(
                response,
                provider=getattr(provider, "provider", "custom"),
                model=getattr(provider, "model", "configured"),
                compacted=compacted,
            )
        finally:
            circuit.lock.release()

    async def complete(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        mode: RunMode,
        role: str,
        allow_cloud_escalation: bool = False,
        coder_retry_count: int = 0,
        requires_tools: bool = False,
        escalation_messages: Sequence[Mapping[str, str]] | None = None,
    ) -> ModelReply:
        if mode not in ("hybrid", "gemini_only", "local_only") or role not in (
            "supervisor", "reader", "coder", "skill"
        ):
            raise ModelRouterError("Invalid run mode or model role")
        if type(coder_retry_count) is not int or coder_retry_count < 0:
            raise ModelRouterError("Invalid coder retry count")

        requested_escalation = allow_cloud_escalation or escalation_messages is not None
        switched = False
        if requested_escalation:
            if (
                mode != "hybrid" or role != "coder" or coder_retry_count < 2
                or allow_cloud_escalation is not True
            ):
                raise EscalationDenied("Hybrid coder escalation needs two retries and explicit approval")
            # The original local conversation is intentionally not normalized,
            # sent or inspected through the cloud path.
            payload = self._diagnostic_messages(escalation_messages)
            candidates = (self.escalation or self.gemini,)
            switched = True
        else:
            payload = normalize_messages(messages)
            if mode == "gemini_only" or (mode == "hybrid" and role == "supervisor"):
                candidates = (self.gemini,)
            else:
                candidates = (self.local, self.local_fallback)

        last: ModelRouterError = ProviderUnavailable("No allowed model provider is configured")
        attempted: set[int] = set()
        for index, provider in enumerate(candidates):
            if provider is None or id(provider) in attempted:
                continue
            attempted.add(id(provider))
            try:
                reply = await self._attempt(provider, payload, requires_tools=requires_tools)
                return replace(reply, switched=reply.switched or switched or index > 0)
            except ModelRouterError as error:
                last = error
        raise last from None

    def availability(self) -> dict[str, str]:
        """Safe configuration metadata; does not probe any network."""
        return {
            "local_llm": "configured_not_probed" if self.local is not None else "not_configured",
            "gemini": "configured_not_probed" if self.gemini is not None else "not_configured",
        }
