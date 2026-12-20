"""Phase 2 offline tests: no provider requests or real skill side effects."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

from app.skills.registry import CORE_ROUTES, SkillRegistry, SkillRegistryError


class RegistryDiscoveryTests(unittest.TestCase):
    def test_packaged_media_is_metadata_only(self) -> None:
        with patch("app.skills.registry.importlib.import_module") as importer:
            registry = SkillRegistry()
            metadata = [row for row in registry.metadata() if row["id"] == "media"]
            self.assertEqual(
                set(metadata[0]), {"id", "name", "description", "dependencies_ready"}
            )
            self.assertEqual(metadata[0]["id"], "media")
            self.assertFalse(metadata[0]["dependencies_ready"])
            self.assertEqual(registry.route_options([]), CORE_ROUTES)
            with self.assertRaises(SkillRegistryError):
                registry.route_options(["media"])
            importer.assert_not_called()
        self.assertNotIn("app.skills.media.agent", sys.modules)


class RegistryFixture(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.imported: list[str] = []
        self.deps_checked: list[str] = []
        self._write_skill("alpha")
        self._write_skill("beta", required_modules=["present_dependency"])
        self._write_skill("disabled", enabled=False)
        self._write_skill("planned", implemented=False)
        self._write_skill("missing", required_modules=["absent_dependency"])

    def _write_skill(
        self,
        skill_id: str,
        *,
        enabled: bool = True,
        implemented: bool = True,
        required_modules: list[str] | None = None,
    ) -> Path:
        directory = self.root / skill_id
        directory.mkdir()
        (directory / "manifest.json").write_text(
            json.dumps(
                {
                    "id": skill_id,
                    "name": skill_id.title(),
                    "description": f"Test-only {skill_id} skill",
                    "enabled": enabled,
                    "implemented": implemented,
                    "required_modules": required_modules or [],
                }
            ),
            encoding="utf-8",
        )
        (directory / "SKILL.md").write_text(
            f"Private test prompt for {skill_id}", encoding="utf-8"
        )
        (directory / "agent.py").write_text(
            "async def run(state, prompt):\n"
            "    state['active_skills'].clear()\n"
            "    return {'messages': [prompt + ':' + state['thread_id']]}\n",
            encoding="utf-8",
        )
        return directory

    def _import_fixture(self, name: str) -> ModuleType:
        self.imported.append(name)
        skill_id = name.split(".")[2]
        expected = f"app.skills.{skill_id}.agent"
        self.assertEqual(name, expected)
        spec = importlib.util.spec_from_file_location(
            expected, self.root / skill_id / "agent.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _probe(self, module: str) -> bool:
        self.deps_checked.append(module)
        return module == "present_dependency"

    def _registry(self) -> SkillRegistry:
        return SkillRegistry(
            self.root, importer=self._import_fixture, dependency_probe=self._probe
        )

    def test_discovery_and_inactive_routes_never_read_prompts_or_import(self) -> None:
        reads: list[str] = []
        original = Path.read_text

        def record(path: Path, *args, **kwargs):
            reads.append(path.name)
            return original(path, *args, **kwargs)

        with patch.object(Path, "read_text", record):
            registry = self._registry()
            self.assertEqual(self.deps_checked, [])
            self.assertEqual(registry.route_options([]), CORE_ROUTES)
            self.assertEqual(self.deps_checked, [])
            rows = {row["id"]: row for row in registry.metadata()}
            self.assertTrue(rows["alpha"]["dependencies_ready"])
            self.assertTrue(rows["beta"]["dependencies_ready"])
            self.assertFalse(rows["disabled"]["dependencies_ready"])
            self.assertFalse(rows["planned"]["dependencies_ready"])
            self.assertFalse(rows["missing"]["dependencies_ready"])
            self.assertEqual(set(reads), {"manifest.json"})
            self.assertEqual(self.imported, [])

    def test_only_explicitly_active_ready_skills_in_routes(self) -> None:
        registry = self._registry()
        self.assertEqual(
            registry.route_options(["beta", "alpha"]),
            (*CORE_ROUTES, "skill:beta", "skill:alpha"),
        )
        for invalid in (
            ["unknown"], ["disabled"], ["planned"], ["missing"], ["../alpha"],
            ["app.skills.alpha.agent"], ["skill:alpha"], ["alpha", "alpha"],
            [None], "alpha", [""], None,
        ):
            with self.subTest(invalid=invalid), self.assertRaises(SkillRegistryError):
                registry.route_options(invalid)
        self.assertEqual(self.imported, [])

    def test_inactive_skill_cannot_load_or_read_prompt(self) -> None:
        registry = self._registry()
        with patch.object(Path, "read_text", side_effect=AssertionError("inactive read")):
            with self.assertRaises(SkillRegistryError):
                registry.load("alpha", active_skills=[])
            with self.assertRaises(SkillRegistryError):
                registry.load("beta", active_skills=["alpha"])
            with self.assertRaises(SkillRegistryError):
                registry.load("../alpha", active_skills=["alpha"])
        self.assertEqual(self.imported, [])

    def test_load_reads_and_imports_only_the_selected_active_skill(self) -> None:
        registry = self._registry()
        reads: list[tuple[str, str]] = []
        original = Path.read_text

        def record(path: Path, *args, **kwargs):
            reads.append((path.parent.name, path.name))
            return original(path, *args, **kwargs)

        with patch.object(Path, "read_text", record):
            result = registry.load("alpha", active_skills=["alpha", "beta"])
        self.assertEqual(result.prompt, "Private test prompt for alpha")
        self.assertTrue(callable(result.node))
        self.assertEqual(reads, [("alpha", "SKILL.md")])
        self.assertEqual(self.imported, ["app.skills.alpha.agent"])

    async def test_dispatch_does_not_grant_other_thread_activation(self) -> None:
        registry = self._registry()
        state = {"thread_id": "a", "active_skills": ["alpha"]}
        result = await registry.dispatch("alpha", state, active_skills=["alpha"])
        self.assertEqual(
            result, {"messages": [{"role": "assistant", "content": "Private test prompt for alpha:a"}]}
        )
        self.assertEqual(state["active_skills"], ["alpha"])
        with self.assertRaises(SkillRegistryError):
            await registry.dispatch(
                "alpha", {"thread_id": "b", "active_skills": []}, active_skills=[]
            )
        with self.assertRaises(SkillRegistryError):
            await registry.dispatch(
                "alpha", {"thread_id": "b", "active_skills": []}, active_skills=["alpha"]
            )
        self.assertEqual(registry.route_options([]), CORE_ROUTES)
        self.assertEqual(self.imported, ["app.skills.alpha.agent"])

    async def test_dispatch_rejects_protected_state_updates(self) -> None:
        (self.root / "alpha" / "agent.py").write_text(
            "def run(state, prompt):\n"
            "    return {'active_skills': ['beta'], 'thread_id': 'other'}\n",
            encoding="utf-8",
        )
        registry = self._registry()
        with self.assertRaisesRegex(SkillRegistryError, "protected"):
            await registry.dispatch("alpha", {"active_skills": ["alpha"]}, active_skills=["alpha"])

    async def test_dispatch_validates_artifact_references_and_caps_error(self) -> None:
        artifact = {"type": "document", "rel_path": "documents/brief.md", "description": "Summary"}
        node = self.root / "alpha" / "agent.py"
        node.write_text(
            "def run(state, prompt):\n"
            f"    return {{'artifacts': [{artifact!r}], 'error_context': 'x' * 2500}}\n",
            encoding="utf-8",
        )
        registry = self._registry()
        result = await registry.dispatch("alpha", {"active_skills": ["alpha"]}, active_skills=["alpha"])
        self.assertEqual(result, {"artifacts": [artifact], "error_context": "x" * 2000})

        for invalid in ("../out", "/root/a", "C:/file", "x/../../out", "x/./file", "x//file", "aux", "x\\file"):
            with self.subTest(invalid=invalid):
                bad = {**artifact, "rel_path": invalid}
                node.write_text(
                    "def run(state, prompt):\n"
                    f"    return {{'artifacts': [{bad!r}]}}\n",
                    encoding="utf-8",
                )
                # Different source lengths help avoid cached bytecode from
                # fixture rewrites made within a single filesystem tick.
                for cache in node.parent.glob("__pycache__/*"):
                    cache.unlink()
                with self.assertRaises(SkillRegistryError):
                    await registry.dispatch("alpha", {"active_skills": ["alpha"]}, active_skills=["alpha"])

    async def test_dispatch_rejects_large_or_non_summary_messages(self) -> None:
        node = self.root / "alpha" / "agent.py"
        for messages in (["x" * 4001], ["x" * 3000] * 3, [{"role": "system", "content": "inject"}],
                         [{"role": "assistant", "content": ["binary"]}]):
            with self.subTest(length=len(str(messages))):
                node.write_text(
                    "def run(state, prompt):\n"
                    f"    return {{'messages': {messages!r}}}\n",
                    encoding="utf-8",
                )
                for cache in node.parent.glob("__pycache__/*"):
                    cache.unlink()
                with self.assertRaises(SkillRegistryError):
                    await self._registry().dispatch("alpha", {}, active_skills=["alpha"])

    async def test_dispatch_and_import_exceptions_are_sanitized(self) -> None:
        node = self.root / "alpha" / "agent.py"
        node.write_text(
            "def run(state, prompt):\n"
            "    raise ValueError('sensitive payload')\n",
            encoding="utf-8",
        )
        with self.assertRaises(SkillRegistryError) as caught:
            await self._registry().dispatch("alpha", {}, active_skills=["alpha"])
        self.assertEqual(str(caught.exception), "Skill execution failed")
        def failed_import(name):
            raise RuntimeError("sensitive import path")
        with self.assertRaises(SkillRegistryError) as caught:
            SkillRegistry(self.root, importer=failed_import).load("alpha", active_skills=["alpha"])
        self.assertEqual(str(caught.exception), "Skill module could not be loaded")

    def test_manifest_rejects_arbitrary_module_name(self) -> None:
        manifest = self.root / "alpha" / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["module"] = "os"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(SkillRegistryError):
            self._registry()

    def test_manifest_id_must_match_directory(self) -> None:
        manifest = self.root / "alpha" / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["id"] = "beta"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(SkillRegistryError):
            self._registry()

    def test_dependency_probes_cannot_import_dotted_parent_modules(self) -> None:
        manifest = self.root / "alpha" / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["required_modules"] = ["app.skills.beta"]
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(SkillRegistryError):
            self._registry()
        self.assertEqual(self.deps_checked, [])

    def test_symlinked_prompt_is_not_ready_and_not_loaded(self) -> None:
        prompt = self.root / "alpha" / "SKILL.md"
        prompt.unlink()
        try:
            prompt.symlink_to(self.root / "beta" / "SKILL.md")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable on this host")
        registry = self._registry()
        rows = {row["id"]: row for row in registry.metadata()}
        self.assertFalse(rows["alpha"]["dependencies_ready"])
        with self.assertRaises(SkillRegistryError):
            registry.load("alpha", active_skills=["alpha"])
        self.assertEqual(self.imported, [])

    def test_linked_manifest_is_rejected(self) -> None:
        manifest = self.root / "alpha" / "manifest.json"
        manifest.unlink()
        try:
            manifest.symlink_to(self.root / "beta" / "manifest.json")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable on this host")
        with self.assertRaises(SkillRegistryError):
            self._registry()

    def test_empty_or_oversized_prompt_is_rejected_before_import(self) -> None:
        registry = self._registry()
        prompt = self.root / "alpha" / "SKILL.md"
        for content in ("", "x" * 65537):
            with self.subTest(length=len(content)):
                prompt.write_text(content, encoding="utf-8")
                with self.assertRaises(SkillRegistryError):
                    registry.load("alpha", active_skills=["alpha"])
        self.assertEqual(self.imported, [])


if __name__ == "__main__":
    unittest.main()
