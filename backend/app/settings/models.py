"""Validated desktop settings; changes affect the next backend startup only."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.config import Settings, validate_local_url
from app.settings.vault import MAX_RECORD, ModelVault, VaultUnavailable

_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@/+~-]{0,127}")
_KEY = re.compile(r"[!-~]{1,384}")
_KEY_FIELDS = ("local_api_key", "gemini_api_key")


class ModelSettingsForm(BaseModel):
    """Full non-secret settings with separately optional write-only keys."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    local_base_url: str | None = Field(max_length=256)
    local_model: str | None = Field(max_length=128)
    gemini_model: str = Field(max_length=128)
    gemini_escalation_model: str = Field(max_length=128)
    local_api_key: str | None = Field(default=None, max_length=384, repr=False)
    gemini_api_key: str | None = Field(default=None, max_length=384, repr=False)

    @field_validator("local_base_url")
    @classmethod
    def endpoint(cls, value: str | None) -> str | None:
        return validate_local_url(value) if value is not None else None

    @field_validator("local_model", "gemini_model", "gemini_escalation_model")
    @classmethod
    def model_name(cls, value: str | None) -> str | None:
        if value is not None and not _MODEL.fullmatch(value):
            raise ValueError("Invalid model identifier.")
        return value

    @field_validator(*_KEY_FIELDS)
    @classmethod
    def api_key(cls, value: str | None) -> str | None:
        if value is not None and (not _KEY.fullmatch(value) or any(c in value for c in ('"', "\\"))):
            raise ValueError("Invalid API key.")
        return value

    @model_validator(mode="after")
    def require_local_pair(self) -> ModelSettingsForm:
        if (self.local_base_url is None) != (self.local_model is None):
            raise ValueError("Local endpoint and model must be configured together.")
        if self.local_base_url is None and self.local_api_key is not None:
            raise ValueError("Configure a local endpoint before its key.")
        return self


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field.")
        result[key] = value
    return result


def _decode_record(raw: bytes | None) -> ModelSettingsForm | None:
    if raw is None:
        return None
    if not raw or len(raw) > MAX_RECORD:
        raise VaultUnavailable("Stored model settings are unavailable.")
    try:
        item = json.loads(raw, object_pairs_hook=unique_pairs)
        if not isinstance(item, dict) or set(item) != {"version", "settings"} or type(item["version"]) is not int or item["version"] != 1:
            raise ValueError("Unknown settings format.")
        return ModelSettingsForm.model_validate(item["settings"])
    except (ValueError, ValidationError, UnicodeError, RecursionError):
        # Do not report Pydantic's raw input or JSON error excerpt.
        raise VaultUnavailable("Stored model settings are unavailable.") from None


def _effective(env: Settings, record: ModelSettingsForm | None) -> Settings:
    if record is None:
        return env
    changes = record.model_dump(exclude_unset=True)
    # An env key is scoped to its configured endpoint; if either source changes
    # later, do not forward it to the other origin by default.
    if record.local_base_url is None or (
        "local_api_key" not in changes and record.local_base_url != env.local_base_url
    ):
        changes["local_api_key"] = None
    result = replace(env, **changes)
    if any(key and any(key in value for value in (
        result.local_base_url or "", result.local_model or "",
        result.gemini_model, result.gemini_escalation_model
    )) for key in (result.local_api_key, result.gemini_api_key)):
        raise ValueError("API keys cannot appear in public model settings.")
    return result


def _public(settings: Settings) -> dict:
    # Fail closed if someone accidentally puts the *known* secret into a
    # public setting. Never return any of the secret-bearing dataclass.
    def public(value, fallback):
        if value is not None and any(key and key in value for key in (
            settings.local_api_key, settings.gemini_api_key
        )):
            return fallback
        return value

    return {
        "local_base_url": public(settings.local_base_url, None),
        "local_model": public(settings.local_model, None),
        "gemini_model": public(settings.gemini_model, ""),
        "gemini_escalation_model": public(settings.gemini_escalation_model, ""),
        "local_api_key_configured": bool(settings.local_api_key),
        "gemini_api_key_configured": bool(settings.gemini_api_key),
    }


class ModelSettingsManager:
    """Single backend-owned controller. No graph or tool access to this API."""

    def __init__(self, vault: ModelVault):
        self._vault = vault
        self._lock = asyncio.Lock()
        self._env: Settings | None = None
        self._active: Settings | None = None
        self._pending: Settings | None = None
        self._storage_available = False

    async def start(self) -> Settings:
        # Environment validation and behavior are unchanged for dev launches.
        self._env = Settings.from_env()
        try:
            record = _decode_record(await asyncio.to_thread(self._vault.read))
            self._active = _effective(self._env, record)
            self._storage_available = True
        except (VaultUnavailable, ValueError):
            self._active = self._env
            self._storage_available = False
        self._pending = self._active
        return self._active

    def status(self) -> dict:
        if self._pending is None:
            raise VaultUnavailable("Model settings are unavailable.")
        return {
            "storage_available": self._storage_available,
            "restart_required": self._active != self._pending,
            "settings": _public(self._pending),
        }

    async def save(self, form: ModelSettingsForm) -> dict:
        if self._env is None:
            raise VaultUnavailable("Model settings are unavailable.")
        async with self._lock:
            try:
                # Re-read rather than overwrite a record that was changed in
                # another Axon window/process. Native replacement is atomic;
                # multi-process simultaneous writes remain outside this scope.
                previous = _decode_record(await asyncio.to_thread(self._vault.read))
                try:
                    existing = _effective(self._env, previous)
                except ValueError:
                    raise VaultUnavailable("Stored model settings are unavailable.") from None
                changes = form.model_dump(exclude_unset=True)
                for name in _KEY_FIELDS:
                    if name not in changes and previous is not None and name in previous.model_fields_set:
                        changes[name] = getattr(previous, name)
                # Never reuse a previously configured local token for a
                # different endpoint unless the user explicitly supplies it.
                if form.local_base_url is None or (
                    form.local_base_url != existing.local_base_url and "local_api_key" not in form.model_fields_set
                ):
                    changes["local_api_key"] = None
                record = ModelSettingsForm.model_validate(changes)
                candidate = _effective(self._env, record)
                data = json.dumps({"version": 1, "settings": changes},
                                  separators=(",", ":"), ensure_ascii=True).encode("utf-8")
                if len(data) > MAX_RECORD:
                    raise ValueError("Model settings exceed storage limits.")
                # Cancellation of a request must not leave our in-memory
                # view incongruent with a completed native credential write.
                task = asyncio.create_task(asyncio.to_thread(self._vault.write, data))
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    await task
                    self._pending = candidate
                    self._storage_available = True
                    raise
                self._pending = candidate
                self._storage_available = True
                return self.status()
            except VaultUnavailable:
                self._storage_available = False
                raise
