# Axon

Local-first desktop AI studio with a modular multi-agent core and explicitly activated skills.

**Status:** Phase 5 adds explicitly enabled media generation, approved optional cloud adapter and a local media gallery to the authenticated live studio and prepared Tauri/Python sidecar. Real paid provider operation, general untrusted code execution and a packaged production desktop release are not verified.

## Desktop download

Download a tested preview from [GitHub Releases](https://github.com/tyc9189354-droid/Axon/releases): Windows x64 `.exe` or macOS 14+ Apple Silicon `.dmg`. No terminal or developer runtimes required. Each passing main push publishes a separate preview and preserves previous releases. macOS bundles are ad-hoc signed, not Apple Developer ID signed or notarized; these are not publisher-signed stable releases; see [installation guide](docs/INSTALLER.md).

## Start here

- [Phase 13 desktop experience and acceptance](docs/PHASE13.md) — model settings, localization, updates and data preservation.

- [Product specification v1.6](docs/spec.md) — authoritative requirements.
- [Agent collaboration rules](AGENTS.md) — responsibilities, handoffs and integration.
- [Architecture](docs/ARCHITECTURE.md) — target boundaries and dependencies.
- [Task board](docs/TASKS.md) — work queue, owners and acceptance criteria.
- [Decision records](docs/DECISIONS.md) — approved baseline and proposed changes.
- [Changelog](docs/CHANGELOG.md) — changes, not a release announcement.
- [CI plan](docs/CI.md) — current and future quality gates.
- [Security foundation](docs/SECURITY.md) — path and token validation, threat model.
- [Desktop shell](docs/DESKTOP.md) — native prerequisites and commands.
- [Phase 3 tools and transport](docs/TOOLS.md) — local runtime, restrictions and API examples.
- [First-launch SSH setup](docs/SSH.md) — Windows/macOS, optional GitHub, pinned remote host and OS-managed inbound setup.
- [Phase 5 media](docs/MEDIA.md) — opt-in configuration, local fallback, approval, media preview and tests.
- [Phase 2 core](docs/CORE.md) — model configuration, offline core demo, checkpoint and approval semantics.

Run the initial documentation check from the repository root:

```sh
python3 scripts/check_governance.py
```

The check verifies required files, local links in governance documents and task dependencies. It does not test the application.

## Local development

Requirements: Python 3.12 and uv; Node.js 22.12+ (Node 24 used in CI); Rust and native OS build tools are required only for Tauri.

Backend (separate terminal):

```sh
cd backend
uv sync --locked
uv run --locked pytest -q
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

GET /health remains public and reports configuration metadata, never secrets. For protected REST/WS supply a fresh SESSION_TOKEN in the launching shell; see [Phase 3 tools and transport](docs/TOOLS.md).

Frontend (repository root):

```sh
npm ci
npm test
npm run build
npm run dev
```

Open http://localhost:1420; connect using the local backend address and the session token from your launching shell. The disconnected UI sends no requests. Thread state is restored by UUID and the session credential stays in memory. For desktop development first prepare the backend with uv sync --locked and use the [desktop guide](docs/DESKTOP.md). No real provider is required for offline tests.

No cloud credentials are required for these checks. A real provider must be explicitly configured for real inference (see the core guide). Browser E2E is a separate command from backend unit tests: build the frontend, select a Chromium executable via AXON_CHROMIUM_PATH or install Playwright Chromium, then run `cd backend && uv run --locked pytest -q e2e`.

Phase 14 stable publication and startup update behavior: see [Phase 14](docs/PHASE14.md).
