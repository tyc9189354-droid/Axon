# Phase 2 core — development guide

The Phase 2 core is a trusted in-process service; Phases 3–5 extend it with protected transport, restricted Reader/Coder tools, live desktop and optional media. See [TOOLS.md](TOOLS.md), [DESKTOP.md](DESKTOP.md) and [MEDIA.md](MEDIA.md) for current runtime scope.

## Local development

From the repository root:

```sh
cd backend
uv sync --locked
uv run --locked pytest -q
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

GET /health reports the initialized graph core separately from the full runtime, including configuration presence and lightweight skill metadata. Provider availability is configuration-only; it does not probe services or report credentials.

The following minimal offline demonstration invokes actual LangGraph and SQLite without cloud or model servers. Run from `backend/`:

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from app.config import MockLLM, ModelRouter
from app.main import create_app

async def demo():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        model = MockLLM('{"route":"finish","task":"","answer":"Offline demo complete"}')
        app = create_app(
            router=ModelRouter(local=model),
            checkpoint_path=root / "axon.sqlite",
            workspace_root=root,
        )
        async with app.router.lifespan_context(app):
            core = app.state.graph_service
            result = await core.start(str(uuid4()), "Plan a task", mode="local_only")
            print(result["status"], result["final_answer"])

asyncio.run(demo())
```

## Model configuration

Copy [backend/.env.example](../backend/.env.example) to backend/.env (ignored by Git) if you explicitly want to configure real providers, and load it with `uv run --env-file .env ...` from backend. Never commit filled secrets. Tests inject MockLLM, not an implicit mock fallback.

- `LOCAL_LLM_BASE_URL`: trusted loopback or literal RFC1918/ULA address, e.g. `http://127.0.0.1:1234/v1`. Public IPs, remote DNS names, credential-bearing URLs and redirects are not allowed. `localhost` is pinned to IPv4 loopback. Set `LOCAL_LLM_MODEL` to the model served by that endpoint. Optional local fallback must be deliberately configured. A LAN endpoint is not automatically private; only use trusted endpoints.
- `GEMINI_API_KEY`: backend-only key; set Gemini routing/escalation model names as needed. No calls on application startup. Choosing hybrid or Gemini-only may send the user prompt to Gemini; no local-only cloud fallback.
- Capability limits and timing settings are configurable. Context fitting uses a conservative UTF-8 size estimate, keeping system/latest-turn instructions, not an exact tokenizer. Circuit state is per provider in memory; it is not persistent or a distributed circuit breaker.
- The real adapters were exercised with mock SDKs and a local loopback HTTP test server. No live Gemini or local LLM inference was performed.

## Checkpoints and HITL

FastAPI lifespan creates the graph, two separate SQLite connections for checkpoints and audit, WAL and busy timeout. Default local DB is workspace/axon.sqlite (ignored by Git). Local checkpoints contain conversation text and should be protected as user data. The app does not encrypt checkpoint files, and process-local locks do not guarantee multi-process orchestration. Do not expose this database or the graph service over the network.

The graph receives a bounded prompt, explicitly allowed mode and active skill IDs. Supervisor validates a structured route against core and activated skill options. Worker responses are planning-only observations; no file/shell/web tools run. The per-run graph budget is 10, coder failure budget 2. Hybrid cloud supervisor sees only outcome metadata from local workers and the explicitly cloud-mode user prompt, not raw local observations.

The trusted single-process GraphService supports `start`, `state`, `resume`, `cancel`, and audit event inspection. The current run uses only its own prompt/observations; prior checkpoint messages remain locally persisted, but are not fed back to later runs yet. Provider mode cannot change within a thread. A pending hybrid coder diagnostic has an action UUID and immutable fixed diagnostic. Approve/reject is persisted once, matched to the thread and action digest, and effect claimed before invoking the cloud adapter. After process restart, interrupted pending checkpoints can be restored. A crash after effect claim fails closed rather than reissuing a paid request. Resume validation is backend-only; future authenticated transports must bind approval and thread ownership to the actual user session. A pending action may be cancelled; running provider requests can be cancelled but cancellation does not guarantee a remote provider reverses already-started work.

## Skill isolation

The registry reads manifest metadata only at discovery, not SKILL.md or agent modules. Route options include only core routes and explicitly enabled, implemented, dependency-ready skill IDs. Loading and dispatch revalidate activation. Trusted skill code is not an OS sandbox; the Phase 5 built-in media skill is opt-in and graph-owned, with paid HITL, validated artifacts and redacted audit. Other skills must separately implement path, HITL and audit guards before destructive or paid operations.

See [spec.md](spec.md), [SECURITY.md](SECURITY.md) and [DECISIONS.md](DECISIONS.md).
