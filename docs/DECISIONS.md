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

## ADR-010 — Phase 3 conservative tool and transport boundary

Status: adopted implementation convention for Phase 3, no spec or wire schema edits. Preserve ADR-009 privacy and exact pending-action semantics.

- Explicit attachments or first-line public URL route directly to Reader. Only local summaries/briefs; gemini_only uses extractive output for document data. Static HTTP reads with pinned public address; Playwright dependency is available but JavaScript/browser execution is not enabled. Supported multilingual MiniLM chosen instead of the spec's illustrative e5 model; cache-only default, lexical fallback.
- Coder emits one bounded proposal, all operations require HITL, exact target snapshot and durable one-shot claim. No arbitrary user-code/shell execution until real OS isolation exists; ephemeral trusted venv compile/diagnostics only. Tool execution ends the run, avoiding autonomous chained mutations.
- Single session token, exact CORS/WS origin, protected file namespace and denied internal/linked files. Per-thread sequence durable, event bodies not retained; reconnect from state. Because v1.6 has no action_id in hitl_response, each socket may act on only the pending identity it was offered once per thread; fresh socket required for a later approval. No provider token streaming or usage fabrication.

Phase 4 must integrate frontend and desktop lifecycle with these restrictions, and general execution needs separate OS isolation work before enabling. File, PDF and index isolation does not defend against every same-user concurrent OS mutation; no changes to docs/spec.md.

## ADR-011 — Phase 4 authenticated local desktop integration

Status: adopted implementation convention in Phase 4; no change to v1.6 API schema or spec. The parent directs Python to atomically bind port 0 on 127.0.0.1 rather than choosing and releasing a candidate port in Rust; child announces bound port only when ready. Native parent verifies Bearer auth before releasing one local main-window IPC connection; stdin EOF triggers graceful stop. Native job/process-group cleanup is a fallback, not a hostile-code sandbox. The compiled developer app expects a pre-synchronized external backend, not a packaged installer. Renderer stores credentials only in memory, restores known threads by UUID and requires exact socket-bound pending approval; no implicit reconnection replay. The editor is read-only with local Monaco diff; PDF safely downloaded, not inline-rendered. Actual provider streaming, user-code edits outside HITL and general sandbox remain deferred.

## ADR-012 — Phase 5 opt-in media execution

Status: conservative implementation within v1.6, no wire schema edits. Administrator enables optional media and prepares FFmpeg/OS speech; metadata does not import skill. Active media routes directly from the user's bounded text (no document attachments or supervisor model disclosure). Cloud adapter attempts only an explicitly configured fixed model/origin after a persistent one-use approval of the exact prompt; local-only never makes cloud calls. No paid retry; fallback is bounded, deterministic abstract PNG keyframes + installed speech + H.264/AAC Ken Burns video and SRT, rather than downloading diffusion models. Single-loop semaphore(1), UUID output area, fixed native commands and cleanup; media CSP allows only local blob playback. No claim of paid provider availability, multilingual voice coverage, whole-machine GPU arbitration or native GUI packaging. See [MEDIA.md](MEDIA.md).

## ADR-013 — Owner-requested desktop SSH onboarding

Status: adopted extension at owner's request (GitHub opt-in, remote host and SSH Server setup for Windows/macOS). Original v1.6 specification and agent wire protocol unchanged. Native sidecar only enables bounded, authenticated setup routes; local first-run initialization creates an isolated Ed25519 remote identity, separate GitHub key only on explicit opt-in. Key files are unencrypted for noninteractive authentication but restricted to the current OS user, outside workspace and inaccessible to the model. GitHub host pin verified against published fingerprint; remote host key must match independently trusted fingerprint. Explicit fixed authentication probes only, no arbitrary shell, proxy, forwarding, password or implicit external requests. Incoming SSH is OS-managed and requires explicit administrative consent; open settings and read local banner, never silently activate service, add authorized keys or modify firewall. Completion means onboarding finished, not external connectivity verified. See [SSH.md](SSH.md).

## ADR-014 — Self-contained desktop installation preview

Owner requests no-command installation. Use a Tauri native installer override, a build-only managed portable Python distribution and locked wheel payload. The installed native launcher uses only its resource path and per-user app data; no installer-time user environment setup, implicit downloads at app startup, or renderer shell access. Development mode remains separate. Release is gated on native package smoke tests, clean-device checks, review of licenses, signing and notarization. No credentials or staged binaries are committed.

## ADR-015 — Native Windows private ACL and gated preview publication

Use handle-based Windows ACL validation with current-user SID and protected DACLs rather than repeated PowerShell subprocesses. No ACL result cache; reparse points and hardlinks fail closed. Native CI verifies actual key creation, tamper rejection and repeated status requests. The preview publication workflow only accepts both validated installer assets, checksums and the exact main SHA's passing regression and governance results. Draft creation precedes publication; no existing tag or release is overwritten. The unsigned preview cannot perform automatic updates. Tauri updater signatures and publisher code signing/notarization are separate future gates.

## ADR-016 — Protected signed updater preparation

Use a fixed stable release endpoint and Tauri signed-version enforcement. Only signed builds enable update checks; the local renderer offers explicit consent and blocks the UI during an update. Application state and SSH identities remain in per-user data. A separate owner-protected signing workflow uploads candidates without release-write access. No production key or Apple/Windows publisher credentials are present. A stable release requires verified installed upgrades, tamper and downgrade rejection, clean-device tests and independent platform signing checks. See [UPDATER.md](UPDATER.md) and [RELEASE.md](RELEASE.md).

## ADR-017 — Direct GitHub file synchronization

Owner requests direct uploads and pulls without shell commands. Use GitHub App device authorization and fixed-origin REST Git data endpoints, not system Git, arbitrary URLs, repository hooks or general network shell access. Session user access tokens remain in backend memory only; refuse broader PAT/OAuth token types; no refresh token persistence. Explicit selected file paths are scoped to projects/github/owner/repo; only regular bounded files, no credential paths, workflow upload, deletion, force push or automatic dirty-file overwrite. Prepare binds branch/head, path, bytes/digest and commit message to a single short-lived approval ID; recheck local and remote state, preserve unrelated remote files via base_tree and commit parent; no force. Pull is a selected-file snapshot and does not merge history. Local file replacement is per-file atomic, not a multi-file transaction. Existing threat model for concurrent same-user filesystem actors applies. User confirms in desktop panel, not model tool invocation. See [GITHUB.md](GITHUB.md).

## ADR-018 — Managed Git worktrees and explicit GitHub Agent

Owner requests full Git history, branch management, PRs, Actions and AI-assisted repair. Retain ADR-017 selected-file mode; extend via an explicit desktop-only GitHub skill (inactive prompts/modules remain unloaded). Use a trusted installed Git binary through fixed argv, isolated child environment, bounded process-tree supervision, no hooks or custom commands, HTTPS-only GitHub remote, no persisted tokens, no forced remote updates. Clone into an Axon-managed workspace independent of Phase 9. One structured operation per run requires persisted one-shot HITL, exact GitHub session and local/remote snapshot; local effects serialize with Coder. GitHub API PR/Actions use narrowly scoped permissions. CI repair is a local-model-only replacement proposal for a selected file and exact failed commit; no arbitrary workflow execution, and commit, push, rerun remain separate approvals. No changes to v1.6 spec or wire envelope. See [GITHUB.md](GITHUB.md).

## ADR-019 — Focused source navigation and module boundaries

Owner requests module separation and reduced development context overhead. Extract graph lifecycle and skill adapters, transport access/peer/state, shared trusted process supervision, SSH profile/storage, GitHub contracts/session/schema/REST, frontend native requests, and Rust runtime construction/tests. Preserve old import surfaces, wire protocol, approval/checkpoint semantics, and inactive skill loading. The generated [file relationship index](FILE_RELATIONSHIPS.md) records static imports plus declared dynamic/cross-process edges; bounded local path/scope queries avoid sending full repositories to models. CI checks deterministic generation. This is a development navigation aid, not an application token-meter or inferred full runtime call graph. No dependencies or spec changes.

## ADR-020 — Automatic immutable preview publication per main push

Owner requests automatic graphical installer releases for every verified main update, retaining history. Use the full source SHA as a deterministic prerelease identifier on the existing native base SemVer, with no manually incremented marker. Validate both installed payloads and their checksums, exact main-push regression/governance/updater-verification results, and ancestry of the source commit on main. Distinct commits can publish independently even if main advances; same-SHA retries preserve existing matched assets, conflicting tags/drafts fail closed. A failed check prevents publication; retry the failed publication job after correction. This is an unsigned preview workflow, not a stable release, native version bump, signed updater or OS code-signing bypass.

## ADR-021 — Complete signed macOS bundle

A DMG is an installation disk image, not the Tauri updater archive. Build both app and dmg for protected macOS candidates; Windows retains NSIS. Before upload require a nonempty unique installer, updater payload and adjacent signature for the platform. The separate verifier still authenticates the exact bytes and signed version with minisign before staging; missing artifacts cannot produce a manifest. No change to release permissions, version policy, updater public key, or Apple notarization requirements.

The Ubuntu-based verifier and media package-installation jobs use an explicit Ubuntu 24.04 LTS runner and its signed Ubuntu archive; unrelated third-party APT sources are excluded only for those commands. Strict APT error handling and executable presence checks prevent false success.

## ADR-021 — Phase 13 desktop configuration and preservation

Owner requests graphical provider settings, localization, update UX and data retention. Explicit user configuration is desktop-sidecar authenticated, with OS credential storage and no renderer persistence of secrets. Fixed loopback port discovery is opt-in and does not inference-probe. Changes apply after restart; no cloud fallback in local-only mode. System/en/zh-TW selection persists only a locale preference. Existing application identifier, workspace path, user data and release tags remain unchanged. Native updater retains fixed GitHub release origin and signed-package checks; actual installed signed cross-version acceptance remains separate. Use disposable installed-runtime relaunch checks and reject failed gates rather than claim a production release. See [PHASE13.md](PHASE13.md).

## Phase 14 — immutable stable channel and two independent acceptance gates

Use reviewed source SemVer increments, protected main-only signing and a separately permissioned draft-to-latest publisher. Each native test fixture signing key is ephemeral, platform-specific and never uploaded. Independent verifier pins the artifact bytes, then native jobs test two-version retained data. Native OS installer tests do not certify active GUI updater behavior, so the explicit native acceptance gate is closed until owner-confirmed clean-device signed Tauri update tests. Keep immutable previews and app data identity unchanged.

## ADR-022 — Repair the unpublished first signed baseline

Owner-approved first-release bootstrap correction. The previously authenticated test-only 0.1.0 release candidate predates the Phase 13 empty offline cache guard, and its Windows Reader timed out before any upgrade in run 50820824049. Preserve those bytes and history; never override a public stable baseline. A dedicated manual main-only protected workflow checks no stable release or v0.1.1 release/tag exists, checks out pinned 7f5043a4bf4d2b15b3e906b1791d5c35f1ce0c77, checks a clean source, updates only synchronized version metadata to unpublished 0.1.1, smoke-tests real installed payloads and independently verifies signatures and version before staging immutable artifacts. No contents-write grant. Production retrieves only a successful run of this workflow on main ancestry, requiring all four jobs passed, and independently re-authenticates the old and candidate version. The installed Reader, data retention, native replacement, updater acceptance and publication gates are unchanged. No source/API contract changes.

## ADR-023 — Independent Windows stable channel

Owner authorizes Windows-only release without relaxing Windows signing, native replacement, data retention or real GUI updater acceptance. Use immutable `windows-vMAJOR.MINOR.PATCH` tags and a separate `windows-latest.json` release asset. A protected publisher advances the fixed `windows-stable-feed` branch manifest only after verifying the versioned release assets, exact tested main SHA, same-run native upgrade plan/report and Windows regression evidence. The feed commit retains history, is not an installer, and never overwrites versioned release assets. Windows-only signed builds embed this feed and accept only the exact repository Windows tag/EXE URL. Dual builds keep their original endpoint, two-platform signatures, tests and owner acceptance gate. If GitHub selects a Windows release as global Latest before the first dual release, no global latest.json is exposed; the dual baseline selector must never consume Windows-only packages. Shared publication concurrency prevents competing publishers. Windows acceptance is exact-source, separately owner-approved, never inferred from installer QA. No version, app identifier, key or workspace path changes.

## ADR-024 — Real Windows GUI updater acceptance on disposable hosted CI

Owner requests automated Windows GUI acceptance without a physical Windows device. Use separate detached fixture worktrees (historical Phase 13 source with synchronized 0.1.1 and exact candidate 0.2.0), a distinct app identifier, fixed loopback-only fixture update origin and a fresh runner-local Tauri signing key. Only fixture config allows loopback HTTP and only its actual installed process exposes local WebView2 CDP; no production source/config, fixed origin, signed-version verification, key, or security capability changes. Independently authenticate both signed installers in Linux; in a fresh hosted Windows VM use real WebView DOM actions and consent, actual Tauri verification/installation, exact executable replacement and automatic restart, authenticated existing backend state and byte-identical fixture user data. Require complete same-run GUI acceptance evidence for the exact SHA and preserve owner-controlled release variables and the protected desktop-signing environment. Production key native upgrade is independently mandatory; fixture packages are not production release candidates. First-release only, review subsequent baseline policy separately.
