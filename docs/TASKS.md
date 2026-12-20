# Axon task board

Baseline: specification v1.6. Phase 1 foundations are implemented in the integration candidate; live runtime remains planned.

Statuses: READY (dependencies done, unclaimed), TODO (not ready), ACTIVE (claimed), REVIEW (candidate available), BLOCKED (reason documented), DONE (verified integrated). A role is not a live session assignment. Lead owns the canonical board and updates status/dependencies after every integration. On claim add session, branch, baseline SHA and exact paths in the handoff log.

| ID | Phase | Status | Owner role | Depends on | Deliverable and acceptance |
| --- | --- | --- | --- | --- | --- | --- |
| AX-001 | 0 | DONE | Lead | - | Governance baseline: documents and local validation script |
| AX-010 | 1 | REVIEW | Backend | AX-001 | Python 3.12 / uv manifest, FastAPI lifespan, typed AgentState and JSON protocol fixtures; offline smoke tests |
| AX-011 | 1 | REVIEW | Security/QA | AX-001 | Path resolution, token/CORS requirements, sandbox threat model and tests for traversal/symlink escapes |
| AX-012 | 1 | REVIEW | Frontend | AX-001 | React + TypeScript skeleton and mock UI; no live backend requirement |
| AX-013 | 1 | REVIEW | Desktop | AX-001 | Tauri skeleton and documented OS prerequisites; build smoke test |
| AX-020 | 2 | TODO | Backend | AX-010 | ModelRouter, MockLLM, circuit breaker, capability profiles; mocked timeout/429/fallback tests |
| AX-021 | 2 | TODO | Backend | AX-010, AX-011, AX-020 | Graph, supervisor, SQLite checkpoints, retry limits and HITL integration; resume/loop tests |
| AX-022 | 2 | TODO | Skills | AX-010 | Lightweight registry metadata and explicit dispatch contract; prove inactive modules/prompts not loaded |
| AX-030 | 3 | TODO | Reader/Coder | AX-021 | Reader PDF/web pipeline, lazy fastembed and LanceDB lock; artifact and offline retrieval tests |
| AX-031 | 3 | TODO | Reader/Coder | AX-021 | Coder tools, venv, UTF-8, 60s timeout, approval/audit and descendant termination tests |
| AX-032 | 3 | TODO | Backend | AX-021, AX-022 | REST/WS events, authenticated range streaming, cancel and reconnect protocol tests |
| AX-040 | 4 | TODO | Frontend | AX-012, AX-032 | Store per thread, live chat, HITL, artifacts, editor/diff, graph; mocked and integrated UI tests |
| AX-041 | 4 | TODO | Desktop | AX-013, AX-032 | Sidecar port/token, launch/stop/close and process-tree checks on Windows/macOS |
| AX-042 | 4 | TODO | Security/QA | AX-030, AX-031, AX-040, AX-041 | Offline end-to-end checks for modes, isolation, HITL, reconnect, cancel and skill inactivity |
| AX-050 | 5 | TODO | Skills | AX-022, AX-042 | Optional media agent, local fallback and GPU mutex; mocked cloud and opt-in tests |
| AX-051 | 5 | TODO | Frontend | AX-050 | Media gallery/player for explicit media artifacts; no inactive media dependency load |

## Handoff log template

- Task / owner / session:
- Baseline SHA / branch / resulting commit:
- Exclusive write paths:
- Acceptance criteria and actual test commands/results:
- Risks, blockers and pending approvals:
- Contract changes / ADR / follow-up:

Phase 1 handoffs (remote base dddbae21c7c6b3b0e0dd1f0dfd2ddce924e8aaf7):
- AX-010 / backend: agent/backend, local 6d72169; backend manifest, state, protocol, health and tests; locked dependency sync and offline tests passed.
- AX-011 / security: agent/security, local 4553073; security helpers, tests, threat model; 19 local tests passed.
- AX-012 / frontend: agent/frontend, local faa7b0d; isolated React mock UI, package lock and store tests; npm tests/typecheck/build passed.
- AX-013 / desktop: agent/desktop, local 332f14c; Tauri shell, assets, static checks and desktop guide; five static checks passed; local cargo unavailable.
- Lead: integrated branch, strict CORS wiring, 32 integrated backend/security tests passed, CI and documentation. Remote native CI pending.

## Next batch

Phase 2 tasks become ready after Phase 1 verification. Finish shared contract review before integrating graph or live UI.
