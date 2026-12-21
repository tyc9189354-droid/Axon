"""No external network or GUI launch: exercise release metadata and auth boundaries."""
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.releases import API, ASSETS, RELEASES, ReleaseDiscovery, candidate, discover, install_release_routes

CURRENT = "a" * 40
NEW = "b" * 40
OLD = "c" * 40


def release(sha=NEW):
    tag = f"v0.1.0-preview.g{sha}"
    return dict(tag_name=tag, target_commitish=sha, draft=False, prerelease=True,
                assets=[dict(name=name, state="uploaded",
                             browser_download_url=f"{RELEASES}/download/{tag}/{name}") for name in sorted(ASSETS)])


class ReleaseTests(unittest.IsolatedAsyncioTestCase):
    def test_strict_asset_and_tag_identity(self):
        self.assertEqual(candidate(release()), (release()["tag_name"], NEW))
        for entry in [dict(release(), draft=True), dict(release(), prerelease=False),
                      dict(release(), target_commitish=OLD), dict(release(), tag_name="latest"),
                      dict(release(), assets=[])]:
            self.assertIsNone(candidate(entry))
        item = release()
        item["assets"][0]["browser_download_url"] = "https://untrusted.example/setup.exe"
        self.assertIsNone(candidate(item))

    async def test_only_forward_descendant_discovered(self):
        seen = []
        def respond(request):
            seen.append(str(request.url))
            self.assertTrue(str(request.url).startswith(API + "/"))
            self.assertNotIn("authorization", request.headers)
            if request.url.path.endswith("/releases"):
                return httpx.Response(200, json=[release(OLD), release(CURRENT), release(NEW)])
            ahead = NEW in request.url.path
            return httpx.Response(200, json={"status": "ahead" if ahead else "behind",
                                              "merge_base_commit": {"sha": CURRENT if ahead else OLD}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            self.assertEqual(await discover(CURRENT, client), release()["tag_name"])
        self.assertEqual(len(seen), 3)

    async def test_invalid_metadata_and_downgrades_fail_closed(self):
        def respond(request):
            if request.url.path.endswith("/releases"):
                return httpx.Response(200, json=[release(OLD)])
            return httpx.Response(200, json={"status": "diverged", "merge_base_commit": {"sha": OLD}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            self.assertIsNone(await discover(CURRENT, client))
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"unexpected": True}))) as client:
            with self.assertRaises(ValueError):
                await discover(CURRENT, client)

    async def test_dev_build_no_network_and_cache(self):
        with patch("app.api.releases.discover", new_callable=AsyncMock) as fetch:
            self.assertEqual(await ReleaseDiscovery(None).check(), {"state": "disabled", "tag": None})
            fetch.assert_not_awaited()
            manager = ReleaseDiscovery(CURRENT)
            fetch.return_value = release()["tag_name"]
            self.assertEqual((await manager.check())["state"], "available")
            self.assertEqual((await manager.check())["tag"], release()["tag_name"])
            fetch.assert_awaited_once()

    async def test_failed_network_not_current(self):
        with patch("app.api.releases.discover", new_callable=AsyncMock, side_effect=httpx.ConnectError("offline")):
            self.assertEqual((await ReleaseDiscovery(CURRENT).check())["state"], "unavailable")


class AuthTests(unittest.TestCase):
    def test_routes_require_local_origin_token_and_fixed_open(self):
        app = FastAPI()
        app.state.session_token = "local-session-test-token"
        install_release_routes(app, None)
        with TestClient(app) as client, patch("app.api.releases.ReleaseDiscovery.open", new_callable=AsyncMock) as opener:
            auth = {"Authorization": "Bearer local-session-test-token"}
            self.assertEqual(client.get("/api/releases/status").status_code, 401)
            self.assertEqual(client.get("/api/releases/status", headers=dict(auth, Origin="https://example.com")).status_code, 403)
            self.assertEqual(client.get("/api/releases/status", headers=auth).json()["state"], "disabled")
            self.assertEqual(client.post("/api/releases/open", headers=auth, json={"url":"https://example.com"}).status_code, 400)
            self.assertEqual(client.post("/api/releases/open?url=bad", headers=auth).status_code, 400)
            opener.assert_not_awaited()
            self.assertEqual(client.post("/api/releases/open", headers=auth).status_code, 200)
            opener.assert_awaited_once()
