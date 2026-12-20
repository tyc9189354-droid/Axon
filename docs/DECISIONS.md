# Architecture decision records

Accepted here means documented from the existing spec or adopted as a development convention, not implemented or independently tested. Product changes require owner approval.

| ID | Status | Decision | Rationale / trade-off |
| --- | --- | --- | --- |
| ADR-001 | Accepted (spec) | Gemini supervisor, local pluggable OpenAI-compatible reader/coder, MockLLM; bounded fallback | Low local cost and provider flexibility; requires explicit data and capability boundaries |
| ADR-002 | Accepted (spec) | Tauri v2 + React/TS + Python/FastAPI + LangGraph | Desktop lifecycle separated from agent service; cross-platform integration testing needed |
| ADR-003 | Accepted (spec) | File-reference handoff and SQLite WAL checkpoints, locked LanceDB writes | Protect context and persist sessions; workspace lifecycle and concurrency need tests |
| ADR-004 | Accepted (spec) | Explicit skill activation with lazy imports | No inactive skill prompt/token overhead; metadata must be available without heavy imports |
| ADR-005 | Accepted (spec) | Session token, strict CORS, path validation, HITL and audited operations | Limit unauthorized side effects; approval + path boundary not equivalent to full OS sandbox |
| ADR-006 | Accepted (development convention) | Lead-managed task DAG, exclusive file ownership, isolated branches/worktrees, reviewed integration | Reduces shared state conflicts; more coordination up front |
| ADR-007 | Accepted (development convention) | Start with offline documentation CI; add real feature gates as manifests/code land | Avoid meaningless passing build jobs; runtime verification remains future work |
| ADR-008 | Proposed | Clarify local_only supervisor routing, cloud escalation permissions, approval identity and replay safety | Spec requires local-only mode but names a Gemini supervisor; resolve before provider/graph integration |

## ADR template

- ID, date, status (Proposed / Accepted / Rejected / Superseded), owner:
- Context and relevant spec sections:
- Options considered:
- Chosen decision and why:
- Consequences, security/privacy implications, compatibility and tests:
- Approval reference and supersedes/superseded-by:

Do not edit historical decisions to hide changes. Add a new ADR and link replacements.

## ADR-009 — Phase 2 fail-closed execution interpretation

Status: adopted as a conservative implementation convention for the Phase 2 task, pending review before exposing a live transport. Does not modify v1.6 or add a new wire field/action. Clarifies the open implementation questions in ADR-008.

- `local_only`: route all roles, including supervisor, to configured local execution or an explicitly injected offline test provider; never use Gemini, even on error.
- `gemini_only`: route model calls to configured Gemini (or explicitly injected tests); do not pretend a failed provider is successful.
- `hybrid`: supervisor uses Gemini, readers/coders use local execution; Coder escalation only after the retry budget, explicit approval, and bounded, redacted diagnostic context. Neither provider failure nor capability mismatch grants permission to upload files or use paid skill APIs.
- Pending action approval is bound to the exact thread, pending action identity and parameters; pause before effect, reject stale/repeated/changed approval. Never execute arbitrary shell or filesystem or paid media effects in Phase 2. Phase 3/5 must integrate actual tools and OS isolation before enabling them.
- The in-process checkpoint service is trusted backend code only. AX-032 must enforce authenticated sessions, resume sequencing and replay protection at the transport edge. Do not weaken or alter the existing WebSocket contract without an approved follow-up decision.

Trade-off: fail-closed behavior can stop a task instead of quietly falling back. This is intentional to protect privacy, provenance and paid usage.
