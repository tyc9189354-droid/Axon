# Axon

Local-first desktop AI studio with a modular multi-agent core and explicitly activated skills.

**Status:** Phase 3 backend with authenticated runtime transport, local document retrieval and approval-bound limited Coder tools. React remains an offline mock and Tauri is a minimal host; general untrusted code execution and a production desktop release are not implemented.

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
- [Phase 3 tools and transport](docs/TOOLS.md) — local runtime, restrictions and API examples.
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

Open http://localhost:1420 for the offline mock studio. It does not call a backend or model; its sessions are in memory. See [desktop guide](docs/DESKTOP.md) before using Tauri.

No cloud credentials are required for these checks.
