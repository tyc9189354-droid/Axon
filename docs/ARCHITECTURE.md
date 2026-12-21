# Target architecture

Status: Phase 3 implements authenticated REST/WS, explicit local Reader ingestion/RAG, approved restricted Coder operations and persistent graph/skills. Phase 4 connects live UI and native sidecar runtime, with browser E2E and native lifecycle gates. Phase 5 implements opt-in media generation and the lazy artifact gallery; arbitrary code execution and native GUI installer remain planned. See [MEDIA.md](MEDIA.md). See [Phase 3 tools](TOOLS.md) and [Phase 2 core](CORE.md). [spec.md](spec.md) v1.6 takes precedence. See [decisions](DECISIONS.md) for rationale.

## Runtime boundaries

```mermaid
flowchart TD
    UI["React + Zustand UI"] -->|REST / JSON WebSocket| API["FastAPI on localhost"]
    TAURI["Tauri v2 desktop shell"] -->|spawn / stop sidecar| API
    API --> GRAPH["LangGraph supervisor / checkpoint"]
    GRAPH --> ROUTER["ModelRouter"]
    ROUTER --> CLOUD["Gemini planner / escalation"]
    ROUTER --> LOCAL["Local OpenAI-compatible LLM"]
    ROUTER --> MOCK["MockLLM for tests"]
    GRAPH --> READER["Reader: PDF / web / RAG"]
    GRAPH --> CODER["Coder: workspace / isolated venv"]
    GRAPH -->|Explicit active_skills only| SKILL["Lazy skill node"]
    READER --> VEC["LanceDB + fastembed"]
    GRAPH --> SQL["SQLite WAL checkpoint / audit"]
    CODER --> GUARD["Path validation / HITL"]
    SKILL --> GUARD
    READER --> WS["Workspace artifacts"]
    GUARD --> WS
```

| Layer | Target paths | Contract |
| --- | --- | --- |
| Desktop | src-tauri/ | Free localhost port and random session token, backend child lifecycle and whole process-tree cleanup |
| Frontend | src/ | React/TypeScript/Tailwind, Zustand by thread_id, Monaco/Diff, React Flow; JSON WS events only |
| Service | backend/app/main.py | REST and WS authentication, CORS, file range responses, FastAPI lifespan |
| Core | backend/app/agents/, config.py | StateGraph, Pydantic routing, ModelRouter, AsyncSqliteSaver, loop/retry budgets |
| Tools/security | backend/app/tools/, security/ | POSIX relative path validation, sandbox, approvals and audited subprocesses |
| Storage | backend/app/memory/ | SQLite WAL with busy_timeout=5000; LanceDB serialized writes; lazy CPU embeddings |
| Skills | backend/app/skills/ | metadata without imports, active skill dispatch only, optional media dependencies |
| Artifacts | workspace/ | projects/, documents/, media_outputs/ when needed; never git-tracked |

## Execution and state

Run request -> authenticated thread -> supervisor -> reader/coder/active skill -> supervisor -> finish. Checkpoint by thread_id; restore pending HITL on reconnect. Supervisor budgets default to 10 iterations, coder 2 local retries before targeted escalation. Reader writes structured briefs; coder and skills hand off artifacts by relative path. Use all AgentState fields and exact event schemas in [spec.md](spec.md) sections 3–4. Every event contains thread_id, seq_id, event_type, timestamp and payload. Do not add incompatible fields/actions without an approved ADR and coordinated contract tests.

API contract: GET /health, /api/threads/{thread_id}/state, /api/skills, /api/files and WS /ws/agent. REST uses Authorization Bearer except file stream query token; WS uses query token. File stream supports range requests. Run modes hybrid, gemini_only and local_only follow the provider policy; if behavior is ambiguous (e.g. local_only supervisor routing), resolve before implementation rather than adding implicit cloud calls. DEV_MODE only for local development, not a security bypass.

## Cross-cutting requirements

- Normalize and resolve paths before use; restrict workspace boundary including symlinks. Path validation alone is not an OS sandbox; document isolation limits and test shell behavior on both target OSes.
- Authorize high-risk operations before execution via LangGraph interrupts, preserve pending action, log decision and outcome with redaction. Cancellation and close must kill descendants.
- Separate lightweight skill discovery from import/execution; media optional group must not load on ordinary requests. Phase 5 gates the fixed-origin cloud media adapter with one-use HITL and serializes local rendering through a single-process event-loop semaphore(1).
- Cloud secrets server-side only. Local endpoints restricted to localhost/LAN. Mock tests require no paid API calls or external model downloads.

## Integration order

Foundation contracts/security first; then core graph, reader/coder, UI and shell integration; skill registry isolation before optional media. Development agents may work in parallel on non-overlapping paths after agreed contracts are available. The runtime agent graph is separate from the development agent organization in [AGENTS.md](../AGENTS.md).

## Owner-requested desktop SSH onboarding

Phase 6 adds native first-launch setup independent of the agent graph. The prepared desktop sidecar alone enables authenticated SSH setup REST routes. Dedicated per-user app data outside workspace contains separate public-key identities, verified host profile and completion marker; existing global SSH configuration remains untouched. Inbound SSH remains an OS-admin decision. See [SSH.md](SSH.md).

## Phase 10 — GitHub Agent

Explicit GitHub skill uses the desktop GitHub App session, dedicated full-history managed Git projects, and the existing graph's durable HITL. Structured operation schemas, fixed Git argv and fixed-origin REST are separated from model planning. No GitHub data enters cloud synthesis; bounded local-model repair/review calls are opt-in and use local-only mode. See [GITHUB.md](GITHUB.md) and ADR-018.

## Phase 11 — source navigation

Use the generated [file relationship index](FILE_RELATIONSHIPS.md) for module scopes, direct imports, declared IPC/HTTP/skill boundaries and targeted neighbor queries. Keep public compatibility facades while moving implementation by responsibility; model prompts and skills remain explicitly activated.
