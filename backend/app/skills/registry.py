"""Discover packaged skill manifests and load only explicitly activated skills.

The registry is an allowlist of trusted, repository-provided code, NOT a sandbox
or an approval system. An activated skill must still obey workspace validation,
HITL and auditing before any high-risk action. The packaged media runtime
requires an operator opt-in and is invoked only by the guarded graph.

The default root is this package. Custom roots/importers/probes are trusted
application/test configuration, never user or model inputs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
from types import ModuleType
from typing import Any


CORE_ROUTES: tuple[str, ...] = ("reader", "coder", "finish")
_ID_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,63}", re.ASCII)
_MODULE_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)
_RESERVED_IDS = frozenset((*CORE_ROUTES, "supervisor"))
_MAX_MANIFEST_BYTES = 16_384
_MAX_PROMPT_BYTES = 65_536
_MAX_RESULT_ITEMS = 32
_MAX_MESSAGE_CHARS = 4_000
_MAX_MESSAGE_TOTAL_CHARS = 8_000
_MAX_ERROR_CONTEXT_CHARS = 2_000
_MANIFEST_KEYS = frozenset(
    {"id", "name", "description", "enabled", "implemented", "required_modules"}
)


class SkillRegistryError(ValueError):
    """Invalid skill metadata, activation, or loading request."""


@dataclass(frozen=True, slots=True)
class _Manifest:
    id: str
    name: str
    description: str
    enabled: bool
    implemented: bool
    required_modules: tuple[str, ...]
    directory: Path


@dataclass(frozen=True, slots=True)
class LoadedSkill:
    """A prompt and trusted node loaded after explicit activation checks."""

    id: str
    prompt: str
    node: Callable[[dict[str, Any], str], Any]
    module: ModuleType


def _valid_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and _ID_PATTERN.fullmatch(value) is not None
        and value not in _RESERVED_IDS
    )


def _installed(module: str) -> bool:
    # Manifests accept only top-level names, so find_spec never imports a
    # dotted module's parent package simply to determine readiness.
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, AttributeError, ValueError):
        return False


def _safe_file(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if directory.is_symlink() or not directory.is_dir() or candidate.is_symlink():
        raise SkillRegistryError("Invalid skill package path")
    try:
        resolved = candidate.resolve(strict=True)
        if resolved.parent != directory.resolve(strict=True) or not resolved.is_file():
            raise SkillRegistryError("Invalid skill package path")
        return resolved
    except (OSError, RuntimeError) as exc:
        raise SkillRegistryError("Skill package file unavailable") from exc


class SkillRegistry:
    """Immutable manifest allowlist; activation is supplied per call/run.

    Discovery reads only manifest.json files. It never reads SKILL.md, imports
    a skill's Python modules, or evaluates a skill's node. Readiness checks
    use top-level dependency discovery and check the existence of node/prompt
    files without opening them.
    """

    def __init__(
        self,
        root: Path | None = None,
        *,
        importer: Callable[[str], ModuleType] | None = None,
        dependency_probe: Callable[[str], bool] | None = None,
        github_enabled: bool = False,
    ) -> None:
        try:
            self._root = (root if root is not None else Path(__file__).parent).resolve(
                strict=True
            )
        except (OSError, RuntimeError) as exc:
            raise SkillRegistryError("Skill registry root unavailable") from exc
        if not self._root.is_dir():
            raise SkillRegistryError("Skill registry root must be a directory")
        self._importer = importer or importlib.import_module
        self._dependency_probe = dependency_probe or _installed
        self._github_enabled = github_enabled
        self._manifests = self._discover()

    def _discover(self) -> dict[str, _Manifest]:
        manifests: dict[str, _Manifest] = {}
        for directory in sorted(self._root.iterdir()):
            # Never follow a linked skill directory, even when within root.
            # Repository-provided skills must be ordinary directories.
            if directory.is_symlink():
                if _valid_id(directory.name):
                    raise SkillRegistryError("Symbolic skill directories are not allowed")
                continue
            if not directory.is_dir():
                continue
            manifest_path = directory / "manifest.json"
            if not manifest_path.exists() and not manifest_path.is_symlink():
                continue
            manifest_path = _safe_file(directory, "manifest.json")
            try:
                if manifest_path.stat().st_size > _MAX_MANIFEST_BYTES:
                    raise SkillRegistryError("Skill manifest is too large")
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise SkillRegistryError("Invalid skill manifest") from exc
            if not isinstance(raw, dict) or set(raw) != _MANIFEST_KEYS:
                raise SkillRegistryError("Invalid skill manifest schema")
            skill_id = raw["id"]
            if not _valid_id(skill_id) or skill_id != directory.name:
                raise SkillRegistryError("Invalid skill manifest ID")
            if skill_id in manifests:
                raise SkillRegistryError("Duplicate skill manifest ID")
            name, description = raw["name"], raw["description"]
            if (
                not isinstance(name, str)
                or not name.strip()
                or len(name) > 128
                or not isinstance(description, str)
                or not description.strip()
                or len(description) > 1024
                or type(raw["enabled"]) is not bool
                or type(raw["implemented"]) is not bool
            ):
                raise SkillRegistryError("Invalid skill manifest metadata")
            modules = raw["required_modules"]
            if not isinstance(modules, list) or any(
                not isinstance(module, str) or not _MODULE_PATTERN.fullmatch(module)
                for module in modules
            ):
                raise SkillRegistryError("Required modules must be top-level names")
            manifests[skill_id] = _Manifest(
                id=skill_id,
                name=name,
                description=description,
                enabled=raw["enabled"],
                implemented=raw["implemented"],
                required_modules=tuple(modules),
                directory=directory,
            )
        return manifests

    def _ready(self, manifest: _Manifest) -> bool:
        if not manifest.enabled or not manifest.implemented:
            return False
        if manifest.id == "github" and self._root == Path(__file__).parent.resolve() and not self._github_enabled:
            return False
        if manifest.id == "media" and self._root == Path(__file__).parent.resolve():
            # Operator opt-in: keep the default core environment strictly
            # offline and dependency-free. PATH probing does not load skill
            # modules, invoke executables, or initialize providers.
            if os.environ.get("AXON_MEDIA_ENABLED", "").lower() != "true":
                return False
            if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
                return False
        try:
            _safe_file(manifest.directory, "agent.py")
            _safe_file(manifest.directory, "SKILL.md")
            return all(self._dependency_probe(module) for module in manifest.required_modules)
        except Exception:
            # Dependency probing can fail for broken installations. Do not
            # expose a provider/package-specific exception or grant readiness.
            return False

    def metadata(self) -> list[dict[str, str | bool]]:
        """List descriptive metadata only; no skill imports or prompt reads."""
        return [
            {
                "id": manifest.id,
                "name": manifest.name,
                "description": manifest.description,
                "dependencies_ready": self._ready(manifest),
            }
            for manifest in self._manifests.values()
        ]

    def _validate_active(self, active_skills: Sequence[str]) -> tuple[str, ...]:
        if not isinstance(active_skills, (tuple, list)):
            raise SkillRegistryError("Active skills must be an explicit sequence of IDs")
        validated: list[str] = []
        for skill_id in active_skills:
            if not _valid_id(skill_id) or skill_id not in self._manifests:
                raise SkillRegistryError("Unknown or invalid skill ID")
            if skill_id in validated:
                raise SkillRegistryError("Duplicate active skill ID")
            if not self._ready(self._manifests[skill_id]):
                raise SkillRegistryError("Skill is disabled or not ready")
            validated.append(skill_id)
        return tuple(validated)

    def route_options(self, active_skills: Sequence[str]) -> tuple[str, ...]:
        """Core-only when inactive; otherwise add validated skill route names."""
        active = self._validate_active(active_skills)
        return (*CORE_ROUTES, *(f"skill:{skill_id}" for skill_id in active))

    def load(self, skill_id: str, *, active_skills: Sequence[str]) -> LoadedSkill:
        """Read one trusted prompt and import its node, only if explicitly active."""
        active = self._validate_active(active_skills)
        if not _valid_id(skill_id) or skill_id not in active:
            raise SkillRegistryError("Skill is not explicitly active")
        manifest = self._manifests[skill_id]
        prompt_path = _safe_file(manifest.directory, "SKILL.md")
        _safe_file(manifest.directory, "agent.py")
        try:
            if prompt_path.stat().st_size > _MAX_PROMPT_BYTES:
                raise SkillRegistryError("Skill prompt is too large")
            prompt = prompt_path.read_text(encoding="utf-8")
            if not prompt.strip():
                raise SkillRegistryError("Skill prompt is empty")
        except (OSError, UnicodeError) as exc:
            raise SkillRegistryError("Skill prompt unavailable") from exc

        # The name is derived solely from the validated manifest ID, never
        # arbitrary model output, user paths, or a manifest-specified module.
        try:
            module = self._importer(f"app.skills.{manifest.id}.agent")
            node = getattr(module, "run", None)
        except Exception:
            raise SkillRegistryError("Skill module could not be loaded") from None
        if not callable(node):
            raise SkillRegistryError("Skill must expose a callable run(state, prompt)")
        return LoadedSkill(id=manifest.id, prompt=prompt, node=node, module=module)

    async def dispatch(
        self, skill_id: str, state: Mapping[str, Any], *, active_skills: Sequence[str]
    ) -> dict[str, Any]:
        """Run a trusted node and return its bounded state update.

        Explicit per-run activation is never changed by a skill result.
        Skills may contribute messages, artifacts and error context. The
        supervisor owns routing, counters, thread identity and HITL state.
        """
        active = self._validate_active(active_skills)
        state_active = state.get("active_skills")
        if state_active is not None and self._validate_active(state_active) != active:
            raise SkillRegistryError("Skill activation differs from run state")
        loaded = self.load(skill_id, active_skills=active)
        # Give the skill a detached state snapshot so accidental in-place
        # modifications cannot alter other threads or the supervisor's state.
        try:
            snapshot = deepcopy(dict(state))
            snapshot["active_skills"] = list(active)
            result = loaded.node(snapshot, loaded.prompt)
            if inspect.isawaitable(result):
                result = await result
        except Exception:
            # Skill exception strings may include paths, payloads or tokens.
            raise SkillRegistryError("Skill execution failed") from None
        return _validate_update(result)


def _artifact_path_valid(value: object) -> bool:
    """Syntactic validation only; consumers must resolve against workspace."""
    if not isinstance(value, str) or not value or len(value) > 1024:
        return False
    return all(
        part not in ("", ".", "..")
        and not part.endswith((" ", "."))
        and not PureWindowsPath(part).is_reserved()
        and not any(c in '<>:"|?*\\' or ord(c) < 32 or ord(c) == 127 for c in part)
        for part in value.split("/")
    )


def _validate_update(result: object) -> dict[str, Any]:
    """Require text summaries and portable artifact references, not bulk data.

    The graph must still resolve artifact paths within the workspace before
    use and review authorization. This is not an OS path or content sanitizer.
    """
    if not isinstance(result, dict) or set(result) - {"messages", "artifacts", "error_context"}:
        raise SkillRegistryError("Skill returned an invalid or protected state update")
    accepted: dict[str, Any] = {}
    if "messages" in result:
        messages = result["messages"]
        if not isinstance(messages, list) or len(messages) > _MAX_RESULT_ITEMS:
            raise SkillRegistryError("Invalid skill message summaries")
        total = 0
        summaries: list[dict[str, str]] = []
        for message in messages:
            if isinstance(message, str):
                content = message
            elif isinstance(message, dict) and set(message) == {"role", "content"}:
                if message["role"] != "assistant":
                    raise SkillRegistryError("Invalid skill message role")
                content = message["content"]
            else:
                # Core LangGraph messages are accepted only as plain-text
                # assistant observations. Do not carry tool calls, images,
                # original metadata or unbounded embedded data across agents.
                from langchain_core.messages import AIMessage

                if not isinstance(message, AIMessage) or message.tool_calls or message.invalid_tool_calls:
                    raise SkillRegistryError("Invalid skill message type")
                content = message.content
            if not isinstance(content, str) or len(content) > _MAX_MESSAGE_CHARS:
                raise SkillRegistryError("Skill message exceeds text summary limit")
            total += len(content)
            if total > _MAX_MESSAGE_TOTAL_CHARS:
                raise SkillRegistryError("Skill message summaries exceed total limit")
            summaries.append({"role": "assistant", "content": content})
        accepted["messages"] = summaries
    if "artifacts" in result:
        artifacts = result["artifacts"]
        if not isinstance(artifacts, list) or len(artifacts) > _MAX_RESULT_ITEMS:
            raise SkillRegistryError("Invalid skill artifact references")
        references = []
        for artifact in artifacts:
            if not isinstance(artifact, dict) or set(artifact) != {"type", "rel_path", "description"}:
                raise SkillRegistryError("Invalid skill artifact reference")
            artifact_type, description = artifact["type"], artifact["description"]
            if (
                not isinstance(artifact_type, str)
                or not artifact_type.strip()
                or len(artifact_type) > 64
                or not isinstance(description, str)
                or len(description) > 500
                or not _artifact_path_valid(artifact["rel_path"])
            ):
                raise SkillRegistryError("Invalid skill artifact reference")
            references.append(dict(artifact))
        accepted["artifacts"] = references
    if "error_context" in result:
        if not isinstance(result["error_context"], str):
            raise SkillRegistryError("Invalid skill error context")
        accepted["error_context"] = result["error_context"][-_MAX_ERROR_CONTEXT_CHARS:]
    return accepted
