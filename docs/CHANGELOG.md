# Changelog

Not a product release log until the application is runnable and verified.

## Unreleased — 2026-12-20

### Added
- Phase 2 ModelRouter with explicit modes, lazy local/Gemini adapters, MockLLM, circuit cooldown, capability-aware context compaction and bounded approved diagnostics.
- Metadata-only discovery and explicit skill activation/load/dispatch with guarded output. Media remains disabled.
- Actual in-process LangGraph supervisor, model-only reader/coder plans, SQLite WAL checkpoint, persisted HITL and audit, resume/cancel/replay handling.
- Offline Phase 2 tests, developer configuration template and core guide.
- Phase 1 FastAPI health/lifespan, typed AgentState and validated wire contracts; uv lock and offline tests.
- Workspace path and token helpers, strict CORS and threat model.
- React/TypeScript/Tailwind offline mock studio with thread-scoped Zustand state, locked npm dependencies and tests.
- Minimal Tauri v2 shell, local-only capability, CSP, native icon assets and static tests.
- Phase 1 GitHub Actions validation for backend/security, frontend and Windows/macOS Tauri compilation.
- Multi-agent development guide and exclusive task ownership / handoff protocol.
- Planned architecture, dependency-driven task board, ADRs and baseline CI plan.
- Governance validation script and a documentation-only GitHub Actions workflow.

### Verified
- Phase 2 integration: 95 distinct local tests passed (86 backend with 158 additional subtests, 4 frontend and 5 desktop static), frontend build and governance passed. Validation CI: Linux/Windows backend, frontend, Windows/macOS desktop static tests and Rust compile checks, and governance all passed; [Phase 2 regression CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50570702037) and [governance CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50570702014). No real provider calls or native runtime/installer tests.
- Phase 1 integration: 41 local distinct tests passed; frontend production build, Linux/Windows backend/security, Windows/macOS Rust compile checks and governance succeeded on the validation branch. Browser interaction and native application launch still require verification.

### Unchanged
- Original v1.6 specification at docs/spec.md.

### Not yet implemented
- Actual reader/coder tools, live provider inference verification, live UI/backend transport, native sidecar lifecycle, complete OS sandbox/tool HITL, installer and end-to-end product tests.
- No release tag or desktop installer.
