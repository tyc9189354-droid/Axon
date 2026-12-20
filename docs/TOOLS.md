# Phase 3 backend tools and transport

This is a local backend developer milestone, not a packaged desktop release. Phase 4 connects the React client and developer Tauri shell to these APIs. See [DESKTOP.md](DESKTOP.md). The v1.6 specification remains authoritative.

## Start the backend

Use Python 3.12 and uv. Set a fresh session token in the launching shell (do not commit it). Both development and production require authentication. Example on Bash:

```sh
cd backend
uv sync --locked
export SESSION_TOKEN="$(uv run --locked python -c 'import secrets; print(secrets.token_urlsafe(32))')"
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Use the same token in the client. Configure local/Gemini models as in [CORE.md](CORE.md). Use only loopback, not a publicly exposed service. For offline tests run `uv run --locked pytest -q`.

## Reader

Place explicitly authorized PDF, TXT, Markdown or HTML files inside `workspace/documents/`. Send a run with their workspace-relative paths, for example:

```json
{"action":"run","thread_id":"a7ad4c4c-3391-48d4-8ef9-8067f7533183","prompt":"Summarize these notes","mode":"local_only","active_skills":[],"attachments":["documents/notes.pdf"]}
```

An explicit first-line `/read-url https://example.org/article` requests one public URL. The backend accepts only HTTP(S) default ports, pins public DNS resolutions, rejects private/special addresses, redirects and compressed content; static text only. No website JavaScript or secondary resources run. Explicit sources go directly to Reader without contacting the supervisor; local-only/hybrid may summarize bounded excerpts via the local provider. In gemini_only, the document brief is extractive, with no private source data sent to Gemini. Output is a workspace-relative Markdown brief. Limit: four explicit sources, 10 MiB per attachment, 2 MiB web body, 256 PDF pages and bounded chunks.

FastEmbed and LanceDB load only on demand; CPU multilingual MiniLM is the selected supported model. By default model initialization tries local cache only; if unavailable lexical retrieval generates a brief instead. To allow the model's one-time download, explicitly set `AXON_EMBED_ALLOW_DOWNLOAD=1` before launching. Model/cache/vector data lives under the non-served `workspace/.axon-reader/` and does not belong in Git. No model weights are bundled. No live remote site, embedding-model download or real provider inference is required for CI. PDF parsing uses native PyMuPDF; hostile input is not isolated in an OS sandbox. No OCR or interactive browser automation yet.

## Coder

A selected Coder may propose ONE structured operation: mkdir, read, write, delete, venv_info or syntax_check. For instance:

```json
{"op":"write","path":"projects/demo/hello.py","content":"print('Hello')\n"}
```

This is a model proposal, not a public standalone command endpoint. All operations (even reads) require approval. The exact operation and target snapshot are checkpointed and hashed; pending action is presented to the authenticated UI. Approval is bound to this action, then durably claimed once before execution. Rejected, cancelled, modified-target or replayed actions cannot execute. Create a project directory with an approved mkdir first. File contents stay local and are passed as artifacts, not copied to a cloud supervisor. Only visible regular, single-link project paths are accepted; bounded UTF-8 reads/writes.

venv_info and syntax_check build a fresh, offline temporary venv and execute only fixed trusted Python diagnostics; a syntax check compiles source without running it. Process trees are grouped/killed on POSIX and placed in a kill-on-close Job Object on Windows. Timeout 60s, bounded output and UTF-8 replacement decoding. No arbitrary shell, package installation, execution of user code/tests or network shell actions are enabled: a venv is not OS sandboxing. An approved actual tool operation completes the current run (no autonomous chain of edits); ordinary prompts still support planning. File races from other privileged/same-user processes remain outside the tested isolation boundary.

## Transport

- GET /health (public configuration/status metadata only).
- GET /api/skills and GET /api/threads/{thread_id}/state (Authorization: Bearer token).
- GET /api/files?path=...&token=... (native HTTP Range; only visible workspace documents/projects/media_outputs; internal database/cache/credentials and symlinks are denied). Files use attachment disposition and no-store; raw HTML/SVG should never be rendered as trusted UI.
- WS /ws/agent?token=... (JSON-only v1.6 run, hitl_response, cancel messages); exact allowed browser origins, validated credentials. A single authenticated desktop session is the trust boundary, not multi-tenant access.

Use GET state to restore checkpoint and latest sequence, then connect WS. An ordinary disconnect leaves work running. The service persists per-thread increasing sequence counters, not every event body; reconnect retrieves the checkpoint rather than replaying history. Server emits node transitions, final text, artifact, HITL, error, cancelled/done events. Actual provider token-by-token streaming/usage accounting and automatic model switch events are not implemented; final text is one token_stream chunk. Due to v1.6's HITL command lacking an action ID, a socket can approve/reject only the specific pending action offered for its thread, once; reconnect before another HITL action on that thread. No feedback text is sent to a provider. File range responses are not an OS-level isolation boundary.

## Security and next steps

Local checkpoint and vector data are not encrypted; the application is single-process, with a shared single-user session and trusted workspace. Enable OS-level isolation and verified lifecycle before general execution. Phase 4 provides authenticated frontend, sidecar token and lifecycle, and offline E2E; [Phase 5 media](MEDIA.md) is separately opt-in and paid cloud generation requires exact HITL approval. Provider inference, general shell and native release packaging remain incomplete.
