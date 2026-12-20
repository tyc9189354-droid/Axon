"""Model configuration and public routing interface.

Secrets are backend environment values, never returned by availability().
Provider construction is lazy; creating this module or a router does not
start a network connection or load either provider SDK.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.models.providers import GeminiProvider, LocalProvider, validate_local_url
from app.models.router import (
    CapabilityError, CapabilityProfile, ContextLimitError, EscalationDenied,
    MockLLM, ModelProvider, ModelReply, ModelRouter, ModelRouterError,
    ModelTimeoutError, ProviderUnavailable, RateLimitError, compact_messages,
    estimated_tokens,
)

__all__ = [
    "Settings", "build_model_router", "ModelRouter", "MockLLM", "ModelReply",
    "ModelProvider", "CapabilityProfile", "ModelRouterError", "ProviderUnavailable",
    "CapabilityError", "ContextLimitError", "EscalationDenied", "RateLimitError",
    "ModelTimeoutError", "compact_messages", "estimated_tokens", "validate_local_url",
]


def _integer(env: Mapping[str, str], name: str, default: int) -> int:
    try:
        return int(env.get(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None


def _number(env: Mapping[str, str], name: str, default: float) -> float:
    try:
        value = float(env.get(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be numeric") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive and finite")
    return value


def _boolean(env: Mapping[str, str], name: str, default: bool) -> bool:
    value = env.get(name, str(default)).lower()
    if value in {"true", "1"}:
        return True
    if value in {"false", "0"}:
        return False
    raise ValueError(f"{name} must be true or false")


@dataclass(frozen=True)
class Settings:
    local_base_url: str | None = None
    local_model: str | None = None
    local_api_key: str | None = field(default=None, repr=False)
    local_max_context: int = 16_384
    local_supports_tools: bool = False
    local_fallback_model: str | None = None
    local_fallback_max_context: int = 8_192
    local_fallback_supports_tools: bool = False
    gemini_api_key: str | None = field(default=None, repr=False)
    gemini_model: str = "gemini-2.5-flash"
    gemini_escalation_model: str = "gemini-2.5-pro"
    gemini_max_context: int = 128_000
    gemini_escalation_max_context: int = 128_000
    model_timeout_seconds: float = 30
    circuit_cooldown_seconds: float = 60

    def __post_init__(self) -> None:
        if self.local_base_url is not None:
            object.__setattr__(self, "local_base_url", validate_local_url(self.local_base_url))
        for maximum, tools in (
            (self.local_max_context, self.local_supports_tools),
            (self.local_fallback_max_context, self.local_fallback_supports_tools),
            (self.gemini_max_context, True),
            (self.gemini_escalation_max_context, True),
        ):
            CapabilityProfile(maximum, tools)
        if not all(math.isfinite(v) and v > 0 for v in (self.model_timeout_seconds, self.circuit_cooldown_seconds)):
            raise ValueError("Model timing values must be positive and finite")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ
        return cls(
            local_base_url=env.get("LOCAL_LLM_BASE_URL") or None,
            local_model=env.get("LOCAL_LLM_MODEL") or None,
            local_api_key=env.get("LOCAL_LLM_API_KEY") or None,
            local_max_context=_integer(env, "LOCAL_LLM_MAX_CONTEXT", 16_384),
            local_supports_tools=_boolean(env, "LOCAL_LLM_SUPPORTS_TOOLS", False),
            local_fallback_model=env.get("LOCAL_LLM_FALLBACK_MODEL") or None,
            local_fallback_max_context=_integer(env, "LOCAL_LLM_FALLBACK_MAX_CONTEXT", 8_192),
            local_fallback_supports_tools=_boolean(env, "LOCAL_LLM_FALLBACK_SUPPORTS_TOOLS", False),
            gemini_api_key=env.get("GEMINI_API_KEY") or None,
            gemini_model=env.get("GEMINI_MODEL") or "gemini-2.5-flash",
            gemini_escalation_model=env.get("GEMINI_ESCALATION_MODEL") or "gemini-2.5-pro",
            gemini_max_context=_integer(env, "GEMINI_MAX_CONTEXT", 128_000),
            gemini_escalation_max_context=_integer(env, "GEMINI_ESCALATION_MAX_CONTEXT", 128_000),
            model_timeout_seconds=_number(env, "MODEL_TIMEOUT_SECONDS", 30),
            circuit_cooldown_seconds=_number(env, "MODEL_CIRCUIT_COOLDOWN_SECONDS", 60),
        )


def build_model_router(settings: Settings | None = None) -> ModelRouter:
    """Configure real providers without a network call; missing providers fail closed.

    Tests inject MockLLM explicitly instead of silently switching to a mock.
    """
    settings = settings if settings is not None else Settings.from_env()
    local: ModelProvider | None = None
    fallback: ModelProvider | None = None
    gemini: ModelProvider | None = None
    escalation: ModelProvider | None = None
    if settings.local_base_url and settings.local_model:
        local = LocalProvider(
            endpoint=settings.local_base_url, model=settings.local_model,
            api_key=settings.local_api_key,
            profile=CapabilityProfile(settings.local_max_context, settings.local_supports_tools),
            timeout_seconds=settings.model_timeout_seconds,
        )
        if settings.local_fallback_model and settings.local_fallback_model != settings.local_model:
            fallback = LocalProvider(
                endpoint=settings.local_base_url, model=settings.local_fallback_model,
                api_key=settings.local_api_key,
                profile=CapabilityProfile(
                    settings.local_fallback_max_context, settings.local_fallback_supports_tools
                ),
                timeout_seconds=settings.model_timeout_seconds,
            )
    if settings.gemini_api_key:
        gemini = GeminiProvider(
            model=settings.gemini_model, api_key=settings.gemini_api_key,
            profile=CapabilityProfile(settings.gemini_max_context, True),
            timeout_seconds=settings.model_timeout_seconds,
        )
        if settings.gemini_escalation_model == settings.gemini_model:
            escalation = gemini
        else:
            escalation = GeminiProvider(
                model=settings.gemini_escalation_model, api_key=settings.gemini_api_key,
                profile=CapabilityProfile(settings.gemini_escalation_max_context, True),
                timeout_seconds=settings.model_timeout_seconds,
            )
    return ModelRouter(
        local, gemini, escalation=escalation, local_fallback=fallback,
        timeout_seconds=settings.model_timeout_seconds,
        cooldown_seconds=settings.circuit_cooldown_seconds,
        sensitive_values=tuple(v for v in (settings.local_api_key, settings.gemini_api_key) if v),
    )
