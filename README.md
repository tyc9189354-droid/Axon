# Axon

Local-first desktop AI studio with a modular multi-agent core and explicitly activated skills.

**Status:** Phase 1 foundations; the React mock studio and FastAPI health service can run independently. Tauri is a minimal host; no actual AI agent execution, backend sidecar integration, or production release yet.

## Start here

- [Product specification v1.6](docs/spec.md) — authoritative requirements.
- [Agent collaboration rules](AGENTS.md) — responsibilities, handoffs and integration.
- [Architecture](docs/ARCHITECTURE.md) — target boundaries and dependencies.
- [Task board](docs/TASKS.md) — work queue, owners and acceptance criteria.
- [Decision records](docs/DECISIONS.md) — approved baseline and proposed changes.
- [Changelog](docs/CHANGELOG.md) — changes, not a release announcement.
- [CI plan](docs/CI.md) — current and future quality gates.
- [Security foundation](docs/SECURITY.md) — path and token validation, threat model.
- [Desktop shell](docs/DESKTOP.md) — native prerequisites and commands.

Run the initial documentation check from the repository root:

```sh
python3 scripts/check_governance.py
```

The check verifies required files, local links in governance documents and task dependencies. It does not test the application.

## Phase 1 local development

Requirements: Python 3.12 and uv; Node.js 22.12+ (Node 24 used in CI); Rust and native OS build tools are required only for Tauri.

Backend (separate terminal):

```sh
cd backend
uv sync --locked
uv run --locked python -m unittest discover -s tests -v
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Only GET /health exists. It reports foundation status and never returns secret values. The full agent graph is not wired.

Frontend (repository root):

```sh
npm ci
npm test
npm run build
npm run dev
```

Open http://localhost:1420 for the offline mock studio. It does not call a backend or model; its sessions are in memory. See [desktop guide](docs/DESKTOP.md) before using Tauri.

No cloud credentials are required for these checks.
