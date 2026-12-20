# Project Specification: Multi-Agent Desktop AI Studio (v1.6 - Skill-Based Modular Architecture)

## 1. Project Overview
Build a local-first, resource-elastic desktop AI Studio using a **Modular Multi-Agent + On-Demand Skill Architecture**:
- **Core Studio (Always-On)**:
  1. **`Supervisor Agent` (Cloud Brain — Gemini API)**: Exclusively handles intent parsing, task decomposition, routing, escalation debugging, and final synthesis (minimal token footprint).
  2. **`Reader Agent` (Local Execution)**: Parses PDFs/webpages locally, runs CPU-based multilingual RAG (`fastembed` + LanceDB), and summarizes via a pluggable local LLM.
  3. **`Coder Agent` (Local Execution + Cloud Escalation)**: Reads/writes local projects, executes code/tests in an isolated `venv` sandbox, and self-debugs via local LLM. Escalates to Gemini only if local retries are exhausted.
- **On-Demand Skill System (`skills/`, Zero Overhead When Inactive)**:
  4. **Explicitly Invoked Skills (e.g., `media` Skill)**: Completely decoupled from Core. Unless explicitly requested by the user via `active_skills` (e.g., `/media` slash command or UI skill chip), the skill's `SKILL.md` prompt, tools, and Python modules are **NEVER imported and consume ZERO prompt tokens**.

## 2. Tech Stack & Resource Strategy
- **Inference & Provider Policy (No Vendor/Software Lock-in)**:
  - **Planner / Escalation Brain**: Google Gemini API (`langchain-google-genai`, `GEMINI_API_KEY`) — e.g., `gemini-2.5-flash` for routing, `gemini-2.5-pro` for escalation.
  - **Local Execution Engine**: Pluggable OpenAI-compatible local endpoint (`LOCAL_LLM_BASE_URL`, e.g., `llama-server`, LM Studio, vLLM, or Ollama) via `langchain-openai` pointed strictly to `localhost` / LAN.
  - **Testing**: Built-in `MockLLM` for offline `pytest`.
  - **Resilience**: `ModelRouter` includes a **Circuit Breaker** (cooldown on `429`/timeout) and **Capability Profiles** (`max_context`, `supports_tools`) with automatic context compaction on fallback.
- **Desktop Shell**: Tauri v2 (Rust) — manages windowing, system tray, OS permissions, startup dependency checks, and spawning/terminating the Python backend (`uv run`).
- **Frontend UI**: React + TypeScript + Tailwind CSS
  - State Management: `Zustand` (keyed by `thread_id`)
  - Code Editor & Diff Viewer: `Monaco Editor` (with Diff view)
  - Agent Workflow Visualization: `React Flow`
  - Real-time Streaming: Native `WebSocket` (JSON events only; never send binary media over WS)
- **Backend & Agent Core**: Python 3.12 + FastAPI (managed via `uv`)
  - Multi-Agent Orchestration: `LangGraph` (`StateGraph` + `AsyncSqliteSaver` initialized strictly inside FastAPI `lifespan`)
  - Async DB Driver: `aiosqlite` (NOTE: do NOT install `sqlite3`, it is stdlib)
- **Local Storage & Zero-Token CPU RAG**:
  - Relational/Checkpoint/Audit DB: `SQLite` in **WAL mode** (`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;`)
  - Vector Store: `LanceDB` (embedded, writes serialized via `asyncio.Lock`)
  - Embeddings: `fastembed` (CPU-only, lazy-loaded on first `Reader` use, configured with a multilingual model such as `intfloat/multilingual-e5-small`).
- **Core Tools**: `PyMuPDF` (`pymupdf`), `Playwright`, `MCP` (Model Context Protocol).
- **Optional Skill Dependencies** (installed via `uv` optional dependency group `[project.optional-dependencies] media = [...]`): `google-genai`, ComfyUI HTTP adapter, local TTS, `FFmpeg`.

## 3. Architecture & Multi-Agent Workflow
Use a **Supervisor (Router) Pattern** built with LangGraph and persistent checkpointing (`thread_id`):

1. **Shared State (`AgentState`) — Pass-by-Reference Rule**:
   - **CRITICAL**: Never dump raw PDFs, large source files, or huge terminal logs into `messages`. Write bulky content to `workspace/` and pass only concise summaries + `rel_path` references to protect local LLM context windows.
   - Fields:
     - `thread_id`: Unique session identifier.
     - `active_skills`: List of explicitly invoked skill IDs for this run (default: `[]`).
     - `messages`: Annotated conversation history (`add_messages`).
     - `task_plan`: Structured subtasks assigned by the Supervisor.
     - `current_agent`: Active node (`supervisor`, `reader`, `coder`, or an active skill node like `skill:media`).
     - `artifacts`: List of `{type, rel_path, description}` (POSIX paths relative to `workspace/`).
     - `iteration_count`: Integer counter to prevent infinite loops (hard limit enforced).
     - `coder_retry_count`: Tracks local debug attempts before escalating to Gemini.
     - `error_context`: Truncated last `stderr` (max 2,000 chars).
     - `pending_action`: Payload of high-risk action awaiting HITL approval.

2. **Core Nodes**:
   - **`supervisor` (Gemini)**: Uses Pydantic structured output to decompose requests and route to `reader`, `coder`, or any skill listed in `active_skills`. Enforces `max_iterations` (default: 10). Handles escalation patches when `coder` hits `max_local_retries`.
   - **`reader` (Local)**: Parses PDFs/URLs, chunks & indexes into LanceDB via `fastembed` (lazy-loaded), uses Map-Reduce / RAG retrieval so local LLM never exceeds safe context, writes structured briefs into `workspace/documents/`.
   - **`coder` (Local + Escalation)**: Reads/writes files inside `workspace/projects/`, runs shell commands/tests in an isolated project `venv` (UTF-8 enforced, timeout 60s). Self-corrects locally up to `max_local_retries` (default: 2); if still failing, escalates truncated `error_context` to `supervisor` (Gemini) for a targeted fix plan.

3. **Explicit Skill System (`skills/registry.py`)**:
   - **Strict Explicit Invocation**: If `active_skills` is empty, `Supervisor` receives ONLY Core routing options (`reader`, `coder`, `finish`) and ZERO skill prompt text.
   - **Lazy Loading**: Skills are imported dynamically via `importlib` ONLY when requested in `active_skills`.
   - **Artifact Handoff**: Skills (such as `skills/media/`) interact with Core strictly via `workspace/` files (e.g., reading `workspace/documents/brief.md`).
   - **`media` Skill Design (Phase 5)**: Two-tier video strategy (cloud video API if configured, guaranteed local fallback via keyframe images + local TTS + `FFmpeg` Ken Burns pan/zoom & subtitles) + `asyncio.Semaphore(1)` GPU mutex.

## 4. API & WebSocket Protocol Contract (STRICT)
- **Authentication**:
  - Standard REST endpoints (`GET /api/threads/{thread_id}/state`, `GET /api/skills`, etc.): `Authorization: Bearer <SESSION_TOKEN>`.
  - WebSocket (`/ws/agent?token=<SESSION_TOKEN>`) & Media/File Stream (`GET /api/files?path=<rel_posix_path>&token=<SESSION_TOKEN>`): query param token.
  - Support `DEV_MODE=true` env var for local development without Tauri.
- **WebSocket Client -> Server Messages**:
  - Start/Continue Run: `{"action": "run", "thread_id": "uuid", "prompt": "user message", "mode": "hybrid" | "gemini_only" | "local_only", "active_skills": [], "attachments": ["documents/a.pdf"]}`
  - HITL Decision: `{"action": "hitl_response", "thread_id": "uuid", "decision": "approve" | "reject", "feedback": "optional note"}`
  - Cancel Run: `{"action": "cancel", "thread_id": "uuid"}`
- **WebSocket Server -> Client Events**:
  - Envelope: `{"thread_id": "uuid", "seq_id": 1, "event_type": "...", "timestamp": "ISO8601", "payload": {...}}`
  - `event_type` enum: `node_start`, `token_stream`, `model_switched`, `usage_update`, `artifact_created`, `hitl_required`, `error`, `cancelled`, `done`.
- **REST Endpoints**:
  - `GET /api/threads/{thread_id}/state`: Restores graph state, artifacts, and pending HITL interrupts on reconnect.
  - `GET /api/skills`: Returns available skill metadata (`id`, `name`, `description`, `dependencies_ready`) without importing heavy skill modules.
  - `GET /api/files`: Uses FastAPI `FileResponse` (native HTTP Range Requests `206 Partial Content`) with strict sandbox validation.
  - `GET /health`: Reports Core status (`GEMINI_API_KEY`, local LLM reachability, `fastembed` status) and detected skills metadata.

## 5. Security, Sandbox & Governance Rules (STRICT)
- **Sidecar Authentication & CORS**:
  - Tauri allocates a free localhost port and generates a random `SESSION_TOKEN`, passing both via env vars to Python.
  - Lock FastAPI CORS strictly to Tauri origins (`tauri://localhost`, `http://tauri.localhost`) and Vite dev server (`http://localhost:1420`).
  - `GEMINI_API_KEY` lives strictly in backend `.env` (or OS keychain) and MUST NEVER be exposed to the frontend.
- **Path Traversal Protection**:
  - Normalize incoming POSIX relative paths, resolve with `Path.resolve()`, and verify `resolved_path.is_relative_to(WORKSPACE_ROOT.resolve())`. Reject symlinks pointing outside `workspace/`.
- **Human-in-the-Loop (HITL) via LangGraph Interrupts**:
  - Pause via `interrupt()` / `interrupt_before` and emit `hitl_required` BEFORE:
    - Deleting or overwriting existing files.
    - Executing destructive/network shell commands (`rm`, `pip/uv install`, `curl`, `sudo`).
    - Invoking paid cloud generation APIs inside any Skill.
- **Audit Logging**: Record all tool invocations, parameters, approval decisions, and execution results in SQLite.
- **Process Tree Lifecycle (Windows/Cross-Platform)**:
  - All subprocesses MUST set `PYTHONUTF8=1` and use UTF-8 decoding with `errors="replace"`.
  - Cancelling a task or closing the Tauri window MUST cleanly terminate the entire subprocess tree.

## 6. Directory Structure (Monorepo)
```text
my-ai-studio/
├── docs/
│   └── spec.md                 # This specification file (v1.6)
├── src-tauri/                  # [Desktop Shell] Tauri v2 / Rust
│   ├── src/
│   │   ├── main.rs             # Window setup, system tray, uv/sidecar spawn & tree kill, token gen
│   │   └── permissions.rs      # OS-level security & path validation
│   └── tauri.conf.json
├── src/                        # [Frontend UI] React + TypeScript
│   ├── components/
│   │   ├── chat/               # Chat UI, /skill trigger, mode switcher, model/token badge, HITL modal
│   │   ├── agents/             # React Flow multi-agent status graph
│   │   ├── editors/            # Monaco Editor + Diff preview
│   │   ├── reader/             # PDF viewer & citation panel
│   │   └── skills/media/       # [On-Demand] Image gallery & video player (rendered only for media artifacts)
│   ├── stores/                 # Zustand stores (keyed by thread_id)
│   └── App.tsx
├── backend/                    # [Agent Core] Python + FastAPI + LangGraph
│   ├── app/
│   │   ├── main.py             # FastAPI lifespan, WS, /health, /api/skills, /api/files, /api/threads
│   │   ├── config.py           # Env vars, ModelRouter (Gemini + Local + Mock + Circuit Breaker)
│   │   ├── agents/             # Core Agents (Always-On)
│   │   │   ├── graph.py        # LangGraph StateGraph + dynamic skill dispatch
│   │   │   ├── state.py        # AgentState TypedDict/Pydantic schema (with active_skills)
│   │   │   ├── supervisor.py   # Gemini planner, routing, loop guard & escalation handler
│   │   │   ├── coder.py        # Local coder agent & escalation trigger
│   │   │   └── reader.py       # Local reader agent & RAG pipeline
│   │   ├── tools/              # Core Tools
│   │   │   ├── code_tools.py   # Sandboxed file I/O & UTF-8 timeout subprocess + tree kill
│   │   │   └── doc_tools.py    # PyMuPDF, Playwright, lazy fastembed + locked LanceDB
│   │   ├── skills/             # On-Demand Explicit Skills (Lazy-Loaded)
│   │   │   ├── registry.py     # Skill discovery, metadata listing & importlib lazy loader
│   │   │   └── media/          # [Phase 5] Loaded ONLY when "media" is in active_skills
│   │   │       ├── SKILL.md    # Prompt instructions injected ONLY when active
│   │   │       ├── agent.py    # Media agent node
│   │   │       └── tools.py    # ComfyUI / Imagen, local TTS, async FFmpeg Ken Burns
│   │   ├── memory/             # SQLite WAL audit logger & LanceDB lock manager
│   │   └── security/           # Path.resolve() sandbox validator & HITL interceptor
│   ├── tests/                  # pytest + pytest-asyncio (MockLLM graph, skill isolation & HITL tests)
│   └── pyproject.toml          # uv manifest (core deps + optional [media] group)
└── workspace/                  # Default sandboxed user output directory
    ├── projects/
    ├── documents/
    └── media_outputs/          # Created on-demand when media skill is used