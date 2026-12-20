import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app


class HealthSmokeTests(unittest.TestCase):
    def test_lifespan_isolated_from_import(self) -> None:
        application = create_app()
        self.assertFalse(getattr(application.state, "lifespan_active", False))
        with TestClient(application) as client:
            self.assertTrue(application.state.lifespan_active)
            response = client.get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "ok")
            self.assertFalse(response.json()["runtime_ready"])
            self.assertEqual(response.json()["local_llm"], "not_checked")
            self.assertEqual(response.json()["skills"], [])
        self.assertFalse(application.state.lifespan_active)

    def test_secrets_are_never_returned(self) -> None:
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "not-a-real-api-key", "SESSION_TOKEN": "not-a-real-token"},
        ), TestClient(create_app()) as client:
            result = client.get("/health")
            self.assertNotIn("not-a-real-api-key", result.text)
            self.assertNotIn("not-a-real-token", result.text)
            self.assertTrue(result.json()["gemini_configured"])

    def test_unimplemented_sensitive_routes_do_not_exist(self) -> None:
        with TestClient(create_app()) as client:
            for route in ("/api/skills", "/api/files", "/api/threads/example/state"):
                self.assertEqual(client.get(route).status_code, 404)

    def test_cors_uses_exact_security_allowlist(self) -> None:
        from app.security import ALLOWED_CORS_ORIGINS
        with TestClient(create_app()) as client:
            for origin in ALLOWED_CORS_ORIGINS:
                response = client.get("/health", headers={"Origin": origin})
                self.assertEqual(response.headers.get("access-control-allow-origin"), origin)
            response = client.get("/health", headers={"Origin": "https://untrusted.example"})
            self.assertNotIn("access-control-allow-origin", response.headers)
