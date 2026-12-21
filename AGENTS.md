# Axon — development agent operating guide

## Authority and scope

- [docs/spec.md](docs/spec.md) is the authoritative v1.6 product contract. Before work, read its overview and relevant sections; read the full specification when changing cross-cutting contracts. This guide governs development, not the application's runtime agents.
- Locate the relevant sections of [architecture](docs/ARCHITECTURE.md), [task board](docs/TASKS.md), [decisions](docs/DECISIONS.md), and [CI plan](docs/CI.md) before claiming a task. Avoid loading unrelated historical handoffs or whole files when a focused section is enough.
- Do not silently change API contracts, the local-first/security rules, technology stack or spec. Document proposed changes in an ADR and obtain owner approval before implementation.
- Never commit credentials, tokens, private user data, databases, downloaded models, local environments, generated media, or runtime workspace content.

## Token-efficient code navigation

- Start with [file relationships](docs/FILE_RELATIONSHIPS.md) for the architecture and scope names. Run `python scripts/code_map.py --scope backend/agents` (replace scope as needed), then `python scripts/code_map.py --path backend/app/agents/graph.py` (replace path). Inspect only the relevant module, its direct dependents and the targeted tests.
- Use `--mermaid` with an exact path for a focused diagram. Do not feed the full [machine-readable graph](docs/code-map.json), all source, lockfiles or full logs to a model. The lookup is entirely local and bounded; expand `--limit` only when necessary.
- Regenerate with `python scripts/code_map.py` after source changes, run `--check`, and commit the generated indexes. CI rejects stale maps. Static imports are not full runtime call graphs; see declared boundary labels and inspect actual callers for dynamic paths.

## Roles and ownership

| Development role | Primary write scope | Responsibility |
| --- | --- | --- |
| Lead / Integrator | AGENTS.md, docs/, .github/, shared contracts | Plan DAG, resolve conflicts, integrate and report |
| Backend | backend/app/agents/, config.py, main.py | ModelRouter, graph, state, APIs |
| Reader / Coder | backend/app/tools/ and corresponding agent modules | Local document and code execution |
| Skills | backend/app/skills/ | Metadata discovery, explicit activation, media |
| Frontend | src/ | React UI, protocol client and state |
| Desktop | src-tauri/ | Tauri lifecycle, sidecar, OS security |
| Security / QA | backend/app/security/, backend/tests/, test infrastructure | Threat review, regression evidence, HITL |

Scopes become real folders only when implementation begins. Shared files, dependency manifests and protocol changes are owned by the integrator or explicitly assigned to exactly one writer. Assign one writer per file even where scopes overlap. Security/QA can review any scope but coordinates edits with the owner.

## Work protocol

1. Synchronize with main; inspect existing changes without discarding them. Record baseline commit and read task acceptance criteria.
2. Lead selects ready tasks whose dependencies are complete. Record task ID, owner (agent/session), branch or worktree, file scope and status in the task board. Only the lead edits the shared board during parallel work.
3. Each agent uses its own branch/worktree (e.g. agent/AX-010-backend). Do not concurrently edit the same working tree or publish directly to main independently. Read-only investigation and non-overlapping implementation can run concurrently.
4. Implement the smallest change matching the task; create tests, avoid unrelated edits. Use mocks for offline tests. Stop and report conflicts, missing information or unsafe actions rather than guessing.
5. Return a handoff: task ID; baseline/commit; changed paths; concise outcome; commands and actual results; unresolved failures; contract changes; follow-up tasks. Refer to large logs/artifacts by relative path, not pasted content.
6. Lead reviews the combined diff, verifies contract and security invariants, updates task/ADR/changelog records, and reruns checks on the integrated candidate. Merge via PR or a checked fast-forward when explicitly authorized; no force pushes or branch protection bypass. Owner approval is required for high-risk actions. A failing or unrun required check must be reported, not marked passed.
7. Verify remote main and record the resulting commit. Do not claim a release or runtime feature just because a document was merged.

## Runtime invariants (from the spec)

- Gemini supervisor + pluggable local OpenAI-compatible execution; support offline MockLLM, bounded retries, loop guard and capability-aware fallback. Do not silently send user files to a cloud provider.
- Pass bulky data by workspace-relative artifact references; truncate stderr to 2,000 chars.
- Explicit skills only: inactive skills consume zero prompt tokens and do not import modules; lightweight metadata discovery is separate.
- HTTP Bearer token, query token for WebSocket/file stream, strict CORS; no real API keys in frontend or logs.
- Enforce resolved-path isolation and reject escaping symlinks. HITL before deletion/overwrite, destructive/network shell commands, and paid skill generation. Approval must bind to the pending action. Audit decisions and tool outcomes without leaking credentials.
- UTF-8 subprocesses, 60s timeout, process-tree cancellation; persistent checkpoints in FastAPI lifespan; SQLite WAL and serialized LanceDB writes.

## Definition of done

- Acceptance criteria satisfied; appropriate tests executed and results recorded; no unreviewed shared-file changes, secrets or spec deviations.
- Reproducible checks run in integrated tree; update task board and relevant docs/changelog. If tests cannot run, mark blocked/review, disclose why.
- Runtime features require actual runtime evidence; the initial governance CI is not an application test.

Actual agent spawning depends on the development tool/session. These rules also work with a single agent simulating roles sequentially; do not claim parallel execution without evidence.
