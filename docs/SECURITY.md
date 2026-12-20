# Security foundation — AX-011

Status: input validation/authentication helpers and Phase 2 checkpoint-bound model diagnostic HITL/audit are implemented; operational sandbox, protected transport, and tool authorization pipeline are **not** yet implemented. [spec.md](spec.md) sections 4–5 remain authoritative.

## Threat model

The sidecar runs locally for one desktop session. Inputs are untrusted even on
loopback: a browser page, local client, repository/file content, model-generated
tool call, or compromised extension can attempt unauthorized requests or
filesystem operations. Local-first is a data-flow preference, not a security
boundary.

| Threat | Foundation control | Remaining work |
| --- | --- | --- |
| Missing, invalid or guessed session credentials | Fail-closed, constant-time token equality and strict Bearer parsing | Auth middleware/dependencies on all protected HTTP and WS operations; secure token generation, rotation and lifecycle |
| Cross-origin browser requests | Exact allowlist for the three specified origins | CORS middleware applied to foundation HTTP service; check WebSocket Origin explicitly (CORS does not protect WS); require authentication |
| Absolute, cross-drive, UNC, ADS, device-name or traversal paths | POSIX relative path validation, portable component checks, canonical workspace containment | Apply checks at every tool/file operation; protect against races and hard links |
| Existing symlink redirects or symlink loops | Resolve prefixes and reject outside paths or resolution failure | Native handle-based or OS-enforced isolation for adversarial concurrent filesystem changes |
| Destructive commands, overwrite or cloud charges | Requirements below | LangGraph HITL interrupts, request-bound approvals, replay protection, audits and cancellation |
| Secret or user-data leakage | No credentials are logged/returned by the helpers themselves | Redact URLs, error chains and audit metadata; local/cloud provider boundaries |

## Helper contract

The Python package `app.security` provides:

- `resolve_workspace_path(workspace_root, relative_path, *, require_exists=False)`:
  returns a canonical absolute `Path` or raises `WorkspacePathError` (a
  `ValueError`). The trusted workspace root must exist and be a directory.
  Incoming paths use POSIX separators even on Windows. Repeated separators
  and `.` normalize; absolute paths, `..`, backslash, drive prefixes,
  alternate data streams, Windows device names, trailing dots/spaces and
  controls are rejected. Existing symlinks are permitted only if their
  resolved prefixes remain inside the workspace. Root aliases and the root
  itself are rejected to guard against accidental whole-workspace operations.
  `require_exists=True` additionally rejects missing targets; callers must
  check required file type and operation-specific subdirectory constraints.
- `verify_session_token(provided, expected)`: returns a boolean; both tokens
  must be nonempty, well-formed and exactly equal. The configured token has
  no insecure fallback. The helper does not generate tokens or measure entropy.
- `verify_bearer_token(authorization, expected)`: requires the Bearer scheme
  and valid token. Use the raw HTTP Authorization header and reject duplicates
  at the transport boundary. Query tokens are only for the spec's WS and file stream.
- `ALLOWED_CORS_ORIGINS`: exact allowlist of `tauri://localhost`,
  `http://tauri.localhost` and `http://localhost:1420`.
  `is_allowed_origin(origin)` checks exact membership, denying missing and
  unlisted origins. A non-browser client without Origin must be separately
  authenticated according to transport policy, not implicitly trusted.

URL-decode an incoming HTTP parameter once at the framework boundary, validate
the resulting text, then use the returned path. Never decode or reinterpret it
again (including via shell syntax). Do not expose chained exceptions or resolved
host paths to clients. For reads also require a regular file; for writes prevent
overwrite unless a matching approval exists. A positive path check is **not** an
authorization decision.

## Secure sidecar configuration

- Bind the sidecar to loopback; use a fresh, cryptographically random session
  token (recommended 32 random bytes encoded URL-safely) for each launch,
  passed from Tauri via environment. Reject absent or malformed token; do not
  default to a shared secret. `DEV_MODE=true` does not disable authentication.
- All sensitive API operations require the proper token; reject ambiguous/multiple
  credential headers or query values. Tokens in URL queries can reach logs,
  histories or referrers: suppress/redact query logging, avoid third-party
  requests from file previews and avoid displaying credential-bearing URLs.
- Use the exact CORS origins; no wildcard origins, reflected origins, or
  broad LAN exposure. Validate browser WebSocket Origin independently.
- Keep Gemini API keys in backend environment or OS keychain, never expose
  secret values to UI/health endpoints, source control or telemetry. Health
  status should report availability/configuration booleans only and must not
  disclose private paths or credentials. Restrict local model base URLs to
  loopback or explicitly intended LAN per spec. Do not silently fall back
  from local-only execution to the cloud.
- Record errors and audit metadata without printing tokens, secrets, query
  URLs, raw private payloads, or internal filesystem paths.

## Isolation, approvals and remaining risks

A Python virtual environment isolates dependencies, **not** privileges or OS
filesystem/network access. Path.resolve containment is a check at a point in
time, not an atomic authorization for later open/create/delete operations.
Concurrent symlink/junction swaps, hard links, malicious filesystem mounts,
and programs spawned with the user's privileges remain risks. Before offering
arbitrary shell commands or destructive filesystem tools, introduce and test
appropriate OS isolation or safe handle-based operations on each supported OS;
limit process privileges, network and workspace access, and ensure descendant
termination on cancellation and window close. Do not claim sandbox security
until the chosen boundary is validated.

The spec requires HITL before existing-file deletion/overwrite,
destructive/network shell commands (including installs), and paid cloud skill
calls. Integrate a persisted pending action with a one-time request identity,
exact approved parameters, invalidation on change or cancellation, and an
audited decision and outcome. An approval does not override path validation,
provider restrictions or an OS safety boundary. Do not execute high-risk
actions until the authorization mechanism is implemented. Phase 3 adds authenticated transport, exact action snapshot/hash approval, durable claims and restricted file/venv operations. The unchanged v1.6 wire contract binds one offered action per thread/socket; reconnect for later approvals. General shell/user-code execution remains disabled. See [TOOLS.md](TOOLS.md) and ADR-010.

## Offline validation

From the repository's `backend/` directory:

```sh
python -m unittest discover -s tests -p "test_security*.py" -v
```

Tests exercise valid/invalid paths, POSIX and Windows-form escapes, internal,
external, dangling and looping symlinks, prefix escape/re-entry, unset and
malformed tokens, Bearer parsing, constant-time comparison and exact origin
allowlist. Symlink tests explicitly skip if the runtime cannot create symlinks;
that is not equivalent to a passed symlink test. Run on native Windows and
macOS as well as Linux before releasing. This command needs only Python 3.12
standard-library modules; it does not start the sidecar, run user commands,
call a model or consume API credits.

### Phase 3 controls and remaining limitations

- A single local session token authorizes all threads; no multi-user tenancy or encryption. Strict HTTP and WS origin checks, query redaction, native range streaming restricted to approved visible directories with hidden/system/credential file denial. Use loopback and disable access logs.
- Reader runs only explicit document paths or first-line public URL commands; pinned public address, no redirects/JS/subresources; cache-only embedding default, opt-in download. Local brief excerpts never route to the cloud. Parser resource isolation and hostile same-user races remain unmitigated by an OS sandbox.
- Coder operations require persisted approval and an exact precondition/digest; reject symlinks, reparse points, hard links, traversal and changed file snapshots. Audit records op and digest, not raw content. Fresh ephemeral venv with bounded fixed diagnostic scripts only; Windows Job Objects/POSIX process group cleanup. Arbitrary commands, third-party installers, project code/tests and network execution disabled.

### Phase 4 controls

The native desktop supervisor starts only the prepared trusted uv/backend command, owns the lifetime and authenticates the loopback endpoint. Python reserves its listener itself (no port race), then publishes the numeric port over stdout. Random Session Token over environment and the sole restricted local IPC, never command-line arguments/logs. Renderer credentials memory-only; refuses non-loopback endpoints/redirects. Pending HITL parameters and proposed changes are displayed as text, file snapshot digest checked before displaying diff; only exact socket offer and one decision, no automatic replay. Untrusted artifacts are decoded/displayed read-only or downloaded via bounded local blobs, not loaded as trusted HTML. Verify all native lifecycle and browser gates before integrating. Unix abrupt host/process crash or deliberate process-group escape is not a sandbox guarantee; GUI/WebView-specific behavior and packaging still require separate native testing.

## Phase 5 media boundary

Optional media defaults disabled; explicit active skill and native readiness are required. No ordinary request imports the media module. Direct text-only execution avoids silently uploading files to the planner or paid provider. Cloud requests require exact persisted HITL, one effect claim and a fixed HTTPS endpoint/model; no retries, redirects or provider URLs. Cancel does not undo a remote request already submitted. Local pipeline runs only trusted PATH executables with fixed scripts, sanitized environment, bounded output and cleanup. Graph validates ordinary nonlinked files inside fresh UUID media directories. Renderer uses bounded signature-checked local Blob playback (no token in DOM) and revokes URLs on close/disconnect/session switch. Same-user OS modifications and third-party media parsers are not a sandbox; do not execute hostile code. See [MEDIA.md](MEDIA.md).

## Native SSH onboarding

First launch uses a native-sidecar-only, Bearer-protected and origin-checked setup API with bounded strict JSON. No SSH route on ordinary browser backend, no agent tool can call it. Only fixed actions are accepted and audit logs record action/outcome without key, host, prompt or raw command data. SSH identity files live in current-user-only app data outside workspace; never modify global user keys or export private material. Host key validation is fail-closed; GitHub separate opt-in, external probe explicit, no password, agent forwarding, arbitrary command or system configuration mutation. OS-managed SSH Server may expose an OS account; require user/admin choice, restrict accounts/network and do not auto-enable. See [SSH.md](SSH.md).
