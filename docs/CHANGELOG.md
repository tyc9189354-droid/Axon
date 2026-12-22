# Changelog

Not a product release log until the application is runnable and verified.

## Unreleased — 2026-12-20

### Fixed
- Configure loopback-only CDP through Tauri WebView options in detached Windows GUI fixtures and diagnose actual process/target readiness; leave production configuration and acceptance gates unchanged.
- Prepare a distinct protected unpublished 0.1.1 upgrade baseline from verified Phase 13 source; the original 0.1.0 candidate predates the Windows offline Reader fix. Preserve all signed payload, native upgrade, data retention and stable publish checks.
- Guard updater retry and installer lifecycle; validate release asset origin and platform, show transfer progress and current native version.
- Pin package installation jobs to Ubuntu 24.04 LTS; use the signed Ubuntu archive for Minisign/FFmpeg and fail immediately on package installation failure.
- Protected macOS signing now builds both app and dmg, generating the signed updater archive alongside the graphical installer. Required platform artifact checks run before upload; missing, empty or duplicate payloads fail closed.

### Added
- Phase 14 signed-only startup update preference, synchronized 0.2.0 candidate version, immutable stable GitHub publication with explicit acceptance gates and native two-version fixture validation.
- Phase 13 English and Traditional Chinese desktop UI with persisted locale, native OS credential-backed graphical model configuration and fixed-loopback detection.
- Repeat installed runtime smoke launches to check workspace, checkpoint, artifact, audit and SSH identity preservation; optional trusted older-runtime compatibility fixture.
- Dependency security audit gates for frontend regression, desktop preview packages and protected signed builds; native installer checks also run on PRs, without publishing.
- Update Vite to 7.3.8 and Tailwind CSS to 4.3.5, removing vulnerable transitive tar (local npm audit: zero findings).
- Automatic per-main-push Windows/macOS graphical preview releases with SHA-derived immutable tags, exact-commit CI gate, independent concurrent releases and preserved history.
- Deterministic source relationship map and bounded path/scope/Mermaid lookup with freshness CI gate.
- Modular graph lifecycle and skill adapters, transport security/peer/state, trusted subprocesses, SSH profile/storage, GitHub contracts/session/REST, native frontend requests and Rust runtime construction; preserve existing interfaces.
- Explicit desktop GitHub Agent with full-history managed Git worktrees, branches, diff and conflict resolution, PR creation/review, Actions diagnostics/rerun and local-only approved source repair; installed Git required for Git worktrees.
- Desktop GitHub direct selected-file pull and atomic multi-file commit upload using GitHub App device authorization and exact transfer review; no local Git CLI or token exposure to the renderer. Live GitHub App setup remains owner-controlled.
- Guarded Tauri signed-updater preparation, explicit user consent, owner-only signing setup helper and candidate workflow; unsigned previews keep updates disabled.
- Graphical Windows x64 and macOS Apple Silicon installer pipeline; explicit unsigned preview release marker, both verified installed payloads, checksum manifest, and exact-main-SHA CI release gate.
- Windows native handle-based SSH ACL inspection/initialization, eliminating repetitive PowerShell startup.
- Owner-requested native first-launch SSH onboarding: isolated remote identity, optional separate GitHub identity, pinned host profile and explicit SSH probes, OS-managed inbound setup and local banner status; no unattended service/firewall modification.
- Phase 5 explicit opt-in media: fixed-origin approval-gated cloud video adapter, deterministic local keyframes, local speech, Ken Burns MP4, UTF-8 SRT, bounded output and semaphore.
- Lazy gallery with local signature-checked Blob previews, media playback/download, /media activation and paid HITL display.
- Optional Linux media tests verify actual local render, mock paid boundary and real Chromium; no external provider calls.
- Phase 4 live React client, strict event parser, per-thread reconnect, exact pending approval, artifacts/downloads, local Monaco preview/diff and React Flow.
- Native Tauri prepared uv sidecar supervisor, random session token, authenticated loopback readiness, single local IPC and parent pipe/process-tree cleanup.
- Browser offline E2E gate and native sidecar lifecycle tests.
- Phase 3 explicit document PDF/HTML/text parsing, safe public web reads, lazy multilingual CPU embeddings, serialized LanceDB retrieval and lexical fallback, local briefs.
- Approval-bound project file read/write/delete/mkdir, offline fresh venv/syntax diagnostics, bounded subprocess output and process-tree cleanup.
- Protected REST metadata/state/file range and JSON WS transport, persistent sequence counters, reconnect, cancel and socket-bound HITL.
- Phase 2 ModelRouter with explicit modes, lazy local/Gemini adapters, MockLLM, circuit cooldown, capability-aware context compaction and bounded approved diagnostics.
- Metadata-only discovery and explicit skill activation/load/dispatch with guarded output. Media was metadata-only through Phase 4; Phase 5 default remains disabled until configured.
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
- Phase 6/7: all 12 applicable validation jobs passed (release-validation fd45360b1e719f1cc2500de0de1517c38f489f3a); Windows ACL suite 36/36 in 3.21 seconds; both actual installed payloads and distribution checks passed. Phase 8: all nine corrected updater-validation jobs passed (ab19163f89ae140d183a932f1e842cdd04a07a73); no production credentials or signed installed upgrade test.
- Phase 5 integration: 228 local distinct tests (177 backend and 158 subtests, 15 frontend, 25 media tool/graph, 3 core and 2 media Chromium E2E, six desktop static), build and governance passed. All nine remote CI jobs passed on candidate 8b4b9b2b201535672b9559f352b783c6a5f79f2f: [regression](https://github.com/tyc9189354-droid/Axon/actions/runs/50634518229) and [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50634518182). Actual offline FFmpeg media and browser preview/download; paid provider mocked. All three core platforms and both native compile/lifecycle gates passed; no skips. Original spec unchanged.
- Phase 4 integration: 197 local distinct tests (177 backend with 158 subtests, 11 frontend, six desktop static, three actual Chromium E2E), production build and governance passed. All eight remote CI jobs succeeded on candidate 495a398992a43f8fc02a11f63f5162ec732c4b23: [regression](https://github.com/tyc9189354-droid/Axon/actions/runs/50633268888) and [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50633268849). Linux/Windows/macOS backend, frontend, browser, and both native shell jobs passed; Windows and macOS each passed three native lifecycle tests. Actual browser exposed native fetch receiver error; fixed before CI. Preliminary macOS fixture reverse-DNS/startup timeout fixed using numeric bind without loosening bounds. Original spec unchanged. No native GUI/installer or real providers tested.
- Phase 3 integration: 183 distinct local tests (174 backend with 158 additional subtests, four frontend and five desktop static), frontend build, governance and real loopback HTTP/WS smoke passed. Initial macOS WS disconnect race fixed with structured cancellation and explicit regression, then all seven cross-platform validation checks passed: [Phase 3 regression CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50571809944) and [governance CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50571809956). All three backend platforms passed 174 tests and 158 subtests, no skips.
- Phase 2 integration: 95 distinct local tests passed (86 backend with 158 additional subtests, 4 frontend and 5 desktop static), frontend build and governance passed. Validation CI: Linux/Windows backend, frontend, Windows/macOS desktop static tests and Rust compile checks, and governance all passed; [Phase 2 regression CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50570702037) and [governance CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50570702014). No real provider calls or native runtime/installer tests.
- Phase 1 integration: 41 local distinct tests passed; frontend production build, Linux/Windows backend/security, Windows/macOS Rust compile checks and governance succeeded on the validation branch. Browser interaction and native application launch still require verification.

### Unchanged
- Original v1.6 specification at docs/spec.md.

### Not yet implemented
- Arbitrary user-code/shell execution, fully isolated OS sandbox, real provider/embedding inference verification, native GUI startup/packaging/installer, tray support and full production end-to-end product tests. Static web reader cannot execute JavaScript; provider-token streaming and usage telemetry remain deferred.
- No release tag or desktop installer.

- Proposed Windows-only signed stable channel: independent Windows tag namespace, fixed channel feed, same-run signature/upgrade/data retention gates and exact-source GUI acceptance. Release and owner acceptance pending.

- Proposed Windows GUI-only fixture acceptance in CI, with actual installed WebView2 updater, signed rejection, automatic restart, state retention and mandatory same-run GUI evidence in protected publication. Real hosted acceptance pending.
