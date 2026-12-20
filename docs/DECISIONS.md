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
