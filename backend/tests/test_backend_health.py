import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.config import ModelRouter


class HealthSmokeTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def app(self):
        root = Path(self.temp.name)
        return create_app(router=ModelRouter(), checkpoint_path=root / "checkpoint.sqlite", workspace_root=root, session_token="")

    def test_lifespan_isolated_from_import(self) -> None:
        application = self.app()
        self.assertFalse(getattr(application.state, "lifespan_active", False))
        with TestClient(application) as client:
            self.assertTrue(application.state.lifespan_active)
            response = client.get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "ok")
            self.assertFalse(response.json()["runtime_ready"])
            self.assertEqual(response.json()["local_llm"], "not_configured")
            self.assertTrue(response.json()["core_graph_ready"])
            self.assertIn("media", [row["id"] for row in response.json()["skills"]])
            self.assertFalse(next(row for row in response.json()["skills"] if row["id"]=="media")["dependencies_ready"])
        self.assertFalse(application.state.lifespan_active)

    def test_secrets_are_never_returned(self) -> None:
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "not-a-real-api-key", "SESSION_TOKEN": "not-a-real-token"},
        ), TestClient(self.app()) as client:
            result = client.get("/health")
            self.assertNotIn("not-a-real-api-key", result.text)
            self.assertNotIn("not-a-real-token", result.text)
            self.assertTrue(result.json()["gemini_configured"])

    def test_sensitive_routes_fail_closed_without_authentication(self) -> None:
        with TestClient(self.app()) as client:
            for route in ("/api/skills", "/api/files", "/api/threads/example/state"):
                self.assertEqual(client.get(route).status_code, 401)

    def test_cors_uses_exact_security_allowlist(self) -> None:
        from app.security import ALLOWED_CORS_ORIGINS
        with TestClient(self.app()) as client:
            for origin in ALLOWED_CORS_ORIGINS:
                response = client.get("/health", headers={"Origin": origin})
                self.assertEqual(response.headers.get("access-control-allow-origin"), origin)
            response = client.get("/health", headers={"Origin": "https://untrusted.example"})
            self.assertNotIn("access-control-allow-origin", response.headers)
