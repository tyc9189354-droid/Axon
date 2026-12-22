# Axon task board

Baseline: specification v1.6. Phase 1 foundations are verified. Phase 2 in-process core is implemented and verified locally and across the validation CI matrix; Phase 3 restricted reader/coder tools and authenticated transport are verified locally and on the native CI matrix. Phase 4 live studio, sidecar and offline integrated QA are verified locally and on the validation CI matrix. Phase 5 optional media generation and lazy gallery are verified locally and on the CI matrix (actual media generation on Linux). Scope limitations remain documented.

Statuses: READY (dependencies done, unclaimed), TODO (not ready), ACTIVE (claimed), REVIEW (candidate available), BLOCKED (reason documented), DONE (verified integrated). A role is not a live session assignment. Lead owns the canonical board and updates status/dependencies after every integration. On claim add session, branch, baseline SHA and exact paths in the handoff log.

| ID | Phase | Status | Owner role | Depends on | Deliverable and acceptance |
| --- | --- | --- | --- | --- | --- | --- |
| AX-001 | 0 | DONE | Lead | - | Governance baseline: documents and local validation script |
| AX-010 | 1 | DONE | Backend | AX-001 | Python 3.12 / uv manifest, FastAPI lifespan, typed AgentState and JSON protocol fixtures; offline smoke tests |
| AX-011 | 1 | DONE | Security/QA | AX-001 | Path resolution, token/CORS requirements, sandbox threat model and tests for traversal/symlink escapes |
| AX-012 | 1 | DONE | Frontend | AX-001 | React + TypeScript skeleton and mock UI; no live backend requirement |
| AX-013 | 1 | DONE | Desktop | AX-001 | Tauri skeleton and documented OS prerequisites; build smoke test |
| AX-020 | 2 | DONE | Backend | AX-010 | ModelRouter, MockLLM, circuit breaker, capability profiles; mocked timeout/429/fallback tests |
| AX-021 | 2 | DONE | Backend | AX-010, AX-011, AX-020, AX-022 | Graph, supervisor, SQLite checkpoints, retry limits and HITL integration; resume/loop tests |
| AX-022 | 2 | DONE | Skills | AX-010 | Lightweight registry metadata and explicit dispatch contract; prove inactive modules/prompts not loaded |
| AX-030 | 3 | DONE | Reader/Coder | AX-021 | Reader PDF/web pipeline, lazy fastembed and LanceDB lock; artifact and offline retrieval tests |
| AX-031 | 3 | DONE | Reader/Coder | AX-021 | Coder tools, venv, UTF-8, 60s timeout, approval/audit and descendant termination tests |
| AX-032 | 3 | DONE | Backend | AX-021, AX-022 | REST/WS events, authenticated range streaming, cancel and reconnect protocol tests |
| AX-040 | 4 | DONE | Frontend | AX-012, AX-032 | Store per thread, live chat, HITL, artifacts, editor/diff, graph; mocked and integrated UI tests |
| AX-041 | 4 | DONE | Desktop | AX-013, AX-032 | Sidecar port/token, launch/stop/close and process-tree checks on Windows/macOS |
| AX-042 | 4 | DONE | Security/QA | AX-030, AX-031, AX-040, AX-041 | Offline end-to-end checks for modes, isolation, HITL, reconnect, cancel and skill inactivity |
| AX-050 | 5 | DONE | Skills | AX-022, AX-042 | Optional media agent, local fallback and GPU mutex; mocked cloud and opt-in tests |
| AX-051 | 5 | DONE | Frontend | AX-050 | Media gallery/player for explicit media artifacts; no inactive media dependency load |
| AX-060 | 6 | DONE | Desktop/Backend | AX-041, AX-042 | Isolated SSH identities, optional GitHub, pinned remote profile and OS-managed server setup |
| AX-061 | 6 | DONE | Frontend | AX-060 | First-run SSH onboarding, explicit actions and status |
| AX-062 | 6 | DONE | Security/QA | AX-060, AX-061 | Actual local key, protected API, browser onboarding and cross-platform CI |
| AX-070 | 7 | DONE | Desktop/Backend | AX-062 | Native Windows NSIS and macOS DMG with isolated portable runtime and user data |
| AX-071 | 7 | REVIEW | Security/QA | AX-070 | Verify installers on target devices, signing/notarization and download/release gate |
| AX-080 | 8 | TODO | Desktop/Security | AX-071 | Signed updater, key provisioning, signed upgrade and tamper rejection tests |
| AX-090 | 9 | REVIEW | Desktop/Backend/Frontend | AX-062 | Desktop GitHub App device login and bounded user-approved file pull and atomic commit upload |
| AX-100 | 10 | REVIEW | Lead/Backend/Frontend | AX-062 | Explicit GitHub skill, full-history managed Git, branches/conflicts, PR and Actions, approved local source repair |
| AX-110 | 11 | DONE | Lead | AX-062 | Behavior-preserving module extraction, deterministic source dependency map, bounded navigation, stale-index CI gate |
| AX-120 | 12 | DONE | Lead | AX-070 | Automatic per-main-SHA graphical preview release, exact checks, historical assets and replay protection |
| AX-130 | 13 | DONE | Desktop | AX-070 | Signed updater interface and lifecycle safety, progress and version/status; real upgrade remains a separate gate |
| AX-131 | 13 | DONE | Frontend | AX-040 | Traditional Chinese/English, system preference and persistent manual switch |
| AX-132 | 13 | REVIEW | Backend | AX-020, AX-062 | Authenticated graphical model settings, protected credentials, explicit trusted endpoint check |
| AX-133 | 13 | DONE | Security/QA | AX-070 | Installer data-preservation and upgrade acceptance harness, independent verification |

| AX-140 | 14 | REVIEW | Desktop | AX-130 | Signed-only automatic check preference, explicit safe installation, manual fallback |
| AX-141 | 14 | REVIEW | Lead | AX-120 | Immutable stable publication after exact-main checks and signed native upgrade |
| AX-142 | 14 | REVIEW | Security/QA | AX-133 | Real two-version Windows/macOS installation and data preservation, independent signatures |
| AX-143 | 14 | REVIEW | Lead | AX-120 | Synchronized source SemVer and explicit version increment guard |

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
- Lead: integrated branch, strict CORS wiring, 32 integrated backend/security tests passed, CI and documentation. Candidate c373984df5d8be2c3e2a548feac7737abccc9784 passed [Phase 1 CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50569682981) (five jobs) and [governance CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50569682939). Linux and Windows backend/security each ran 32 tests with no skips; frontend 4 tests and build succeeded; macOS and Windows desktop each passed 5 static tests and cargo check. Browser interaction/full native launch and Cargo.lock remain unverified/not committed.

Phase 2 handoffs (remote base 8c608c94afa0f25c1173d36bbc0f88b31c021ab9):
- AX-020 / router: agent/ax020, local 3a7592a; config, models source, dependency lock, model tests; 22 new offline tests passed.
- AX-022 / skills: agent/ax022, local b6f1b7f; manifest, registry and isolation tests; 16 new tests passed.
- AX-021 / graph: agent/ax021, local 97b2ab7 (started after AX-020/022 were integrated); graph, worker planning, SQLite audit/checkpoint, lifespan and tests. Full 86 backend tests and 158 subtests passed. Trusted single-process core only, no live transport/tool execution.
- Lead: 86 backend tests, 4 frontend tests and 5 desktop static tests passed; npm production build and governance passed; candidate 0ee747f1ddcd3becf75a8e64b1ca3e715400729e passed all five regression jobs and governance: [Phase 2 regression CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50570702037) and [governance CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50570702014). Linux and Windows each passed 86 backend tests and 158 subtests; frontend tests/build and both desktop static/compile checks passed. No paid calls; original spec hash preserved.

## Next batch

AX-030, AX-031 and AX-032 were claimed in parallel, with separate worktrees at local baseline 200b3c7 matching remote main db702526bb68895e842619b4c8f6595deb2dab4d. Actual protected runtime transport must review ADR-008/009 and approval binding, while tools must not bypass sandbox/HITL gates.

Phase 3 claims (remote base db702526bb68895e842619b4c8f6595deb2dab4d):
- AX-030 / reader: agent/ax030, reader agent, isolated worktree; exclusive doc_tools.py, reader.py, reader tests.
- AX-031 / coder: agent/ax031, coder agent, isolated worktree; exclusive code_tools.py, coder.py, coder tests.
- AX-032 / transport: agent/ax032, transport agent, isolated worktree; exclusive main.py, api package, transport and health tests.
- Lead: shared graph/state/audit, dependencies and lock, integration tests, governance and CI.

Phase 3 handoffs:
- AX-030 / reader: agent/ax030, local 85f8d32; 38 targeted tests (actual PDF parsing and LanceDB with deterministic vectors, offline SSRF checks).
- AX-031 / coder: agent/ax031, local 5feaab8; 20 targeted tests (actual temporary venv, compile-only diagnostics, approval, changed target, process-tree timeout/cancel); arbitrary user-code execution disabled.
- AX-032 / transport: agent/ax032, local 18df9a0 and 561347b; 31 targeted transport/health tests (27 new); authenticated range, state, socket approval, cancellation and reconnect.
- Lead: local integrated 174 backend tests plus 158 subtests, four frontend tests, five desktop static tests and production frontend build passed. Governance passed; initial validation candidate 0ba525ca3ddbdf3bf5ece6178e71df782b153231 passed Linux and Windows backend, but macOS exposed ASGI cancellation during WebSocket disconnect. Fixed by structured AnyIO peer task group, shielded commit/cancellation and regression test (local a1c396f); corrected candidate cbe348eb88fa800efcc3e761611270c95dbfe886 passed all six regression jobs and governance ([Phase 3 regression CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50571809944) and [governance CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50571809956)). Linux, Windows and macOS each ran 174 backend tests and 158 subtests without skips; both Tauri compile checks succeeded. Local actual loopback HTTP/WS smoke also passed. Original spec unchanged. For scope limitations and safe defaults see [TOOLS.md](TOOLS.md).

Phase 4 readiness: AX-040 and AX-041 are READY; AX-042 remains TODO until both are implemented. Full arbitrary project execution, OS isolation, dynamic browser retrieval, model streaming/usage and real provider/embedding verification remain open scope, not certified by this gate.

Phase 4 claims (remote base 769847db4525698381b7594460466699e29e7e1d; local baseline 020ac8e):
- AX-040 / phase4_frontend: agent/ax040, exclusive src/, package manifest/lock and frontend build config.
- AX-041 / phase4_desktop: agent/ax041, exclusive src-tauri/.
- Lead: backend sidecar startup/readiness contract, shared integration, CI and docs. AX-042 begins only after both component handoffs.

Phase 4 implementation handoffs:
- AX-040 / frontend: agent/ax040, local 708540a; 11 tests and production build passed. Actual Chromium QA identified unbound browser fetch; lead fixed receiver in c630bbe and reran tests/build.
- AX-041 / desktop: agent/ax041, local 8f620ab; six static checks passed; three native lifecycle tests require Windows/macOS CI. Lead added actual Python sidecar and two subprocess tests. Initial native macOS readiness fixture timed out; fixed unnecessary reverse DNS in numeric loopback fixture (0c3e04d, lead b079b52) without loosening timeouts.
- AX-042 / QA: agent/ax042, local b525cae (lead cherry-pick 099bf5b); real loopback HTTP/WS smoke and three actual Chromium E2E tests passed with MockLLM, including mode/session isolation, HITL reject/restore/approve, artifact preview/download and cancellation.
- Lead: integrated 177 backend tests and 158 subtests, 11 frontend tests, six desktop static checks and three browser tests; production build passed. Original specification remains unchanged. Remote cross-platform validation completed before DONE.

Phase 4 verified integration: candidate 495a398992a43f8fc02a11f63f5162ec732c4b23 passed all eight CI jobs: [regression](https://github.com/tyc9189354-droid/Axon/actions/runs/50633268888) and [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50633268849). All three backend platforms each passed 177 tests and 158 subtests; frontend 11/11 and production build, Chromium 3/3, Windows/macOS each six static and three native lifecycle tests plus cargo check passed. No skips. macOS reported five dependency deprecation warnings. No real paid providers or native GUI/installer verification. AX-050 is READY; AX-051 depends on AX-050.


Phase 5 claim (remote main c8f49ef9d59b756b656c0fbc3835c901891cd761; local baseline efec762):
- AX-050 / media: agent/ax050-media, exclusive backend/app/skills/media/ and optional media tool tests.
- AX-050 / graph: agent/ax050-graph, exclusive backend/app/agents/graph.py and shared skill registry/approval wiring, optional graph tests.
- AX-051 / frontend: agent/ax051, exclusive src/; preparation against agreed artifact/approval contract only, integration depends on AX-050.
- QA: agent/ax050-qa, exclusive backend/media_e2e/; tests against the actual optional backend and production browser build.
- Lead: optional dependency manifest/lock, desktop CSP, documentation, CI and checked integration.


Phase 5 implementation handoffs:
- AX-050 / media: agent/ax050-media, 7863a2d; actual local fallback (2 PNG, H.264/AAC MP4 and SRT); fixed-origin cloud adapter mocked, semaphore/cancellation tests. Eight targeted tests passed.
- AX-050 / graph: agent/ax050-graph, 0c7853f; exact persisted paid HITL, inactive readiness, validated artifacts, no attachment/cloud bypass. Integrated optional media suite 25/25 passed.
- AX-051 / frontend: agent/ax051, 9009e9e; gallery, media-only Blob display, slash/checkbox ready activation and exact paid prompt. 15/15 frontend tests and build passed.
- QA: agent/ax050-qa, 0d0342e and cc37578; actual Chromium 2/2 media E2E passed (local MP4 metadata, image preview, download, session/SQLite restore, mock cloud approval/reject). No paid calls.
- Lead: lock optional extra, CSP, CI, full backend 177 tests plus 158 subtests and six static native configuration checks passed. Original spec unchanged. Full candidate CI completed before DONE.


Phase 5 verified integration: candidate 8b4b9b2b201535672b9559f352b783c6a5f79f2f passed all nine CI jobs: [regression](https://github.com/tyc9189354-droid/Axon/actions/runs/50634518229) and [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50634518182). Linux/Windows/macOS each backend 177 tests and 158 subtests; frontend 15 tests and production build; Chromium core E2E 3 tests; Linux optional media 27 tests (including 2 real Chromium media E2E); Windows/macOS each six static and three native lifecycle tests with cargo check. No skips. macOS five dependency deprecation warnings; Monaco build chunk-size warning. All scheduled Phase 0–5 tasks are DONE within documented scope; real cloud inference, native media generation on macOS/Windows, native GUI/installer, full OS sandbox and Cargo.lock remain outside this gate. No release tag.


Phase 6 SSH onboarding claim (owner request: all three modes, GitHub optional; remote main 6fd1dc9ac42fda87561209622941704f12d57b0b):
- AX-060 / SSH runtime: agent/ax060, exclusive backend/app/ssh/ and backend/ssh_tests/test_ssh_runtime.py.
- AX-061 / frontend: agent/ax061-ssh-ui, exclusive src/. Prepare against agreed desktop API; integration after AX-060.
- AX-062 / QA: agent/ax062-ssh-qa, exclusive SSH API and browser tests.
- Lead: desktop-only REST wiring, audit, system settings handoff, CI and documentation.

Phase 7 installer preparation: owner requests installation without terminal commands. Separate installer-prep worktree from SSH validation; acceptance remains blocked until AX-062 is done and the native packaging/install gates are verified. See [INSTALLER.md](INSTALLER.md).

Phase 6/7 release-integration: native handle-based Windows ACL replacement to address previous SSH CI timeout, installed-payload SSH onboarding smoke test, exact-SHA regression gates and unsigned prerelease publication via explicit tag marker. Prior package validation 50638675899 passed both Windows and Apple Silicon installed payload tests; previous SSH validation 50637850307 cancelled Windows due to timeout. Final status remains pending integrated validation. Automatic updater is a separate signed-update gate.

Phase 6/7 verified: release-validation fd45360b1e719f1cc2500de0de1517c38f489f3a passed all 12 required jobs ([regression](https://github.com/tyc9189354-droid/Axon/actions/runs/50641360373), [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50641360298), [installer and distribution](https://github.com/tyc9189354-droid/Axon/actions/runs/50641360305)). Windows native ACL onboarding suite 36/36 (3.21 seconds); actual Windows silent installer and Apple Silicon disk-image payload smoke tests passed, including SSH onboarding. Distribution assets verified; preview publish intentionally skipped outside main. AX-071 remains REVIEW until production signing, clean-device GUI and publication gates are verified.

Phase 8 candidate: updater-validation ab19163f89ae140d183a932f1e842cdd04a07a73 passed eight regression jobs and governance ([regression](https://github.com/tyc9189354-droid/Axon/actions/runs/50642634658), [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50642634717)). Initial pinned plugin API incompatibility corrected and native compile/lifecycle checks passed on both OSes. Local 20 frontend and 15 static tests passed; ephemeral test signing and version metadata passed. The owner has not provisioned production credentials. Unsigned build updater remains disabled; no production signed upgrade or publisher/notarization claim. AX-080 remains open.

AX-080 follow-up: one-time local signing-key generation, independently verified candidate manifest and real ephemeral signature rejection CI. Production key must be generated and provisioned by owner on trusted computer. Signed release candidates remain non-public until owner credentials and installed update acceptance gates complete. GitHub IDE repository operations are separate from updater signing and from the existing optional SSH onboarding; scope pending owner selection.

Phase 9 AX-090 claim: owner requests direct GitHub file upload and pull. Lead/this session owns backend/app/github/, backend/app/api/github_sync.py, desktop route registration, frontend GitHub panel/client, tests, docs and CI. Baseline main 42a1ac67d1db1256ef0db02a652911bf7a0492ee; validation branch github-validation. No changes to spec or model-facing tools. Actual GitHub App registration and live private repository testing remain owner-controlled.

Phase 10 AX-100 claim and handoff: owner requests native-language GitHub and full Git collaboration. Lead/session owns backend/app/github/worktree.py, backend/app/skills/github/, graph/lifespan/registry, related UI, tests and docs. Baseline github-validation fe5fa8e46e1933405aa6e071ac489292fda5058e (all nine Phase 9 CI checks passed; live GitHub setup still pending). New candidate includes full-history ordinary Git worktrees, Git branch/status/diff/conflict resolution, approved PR/reviews and Actions status/rerun, and local-only source repair. Validation uses real local Git and mock GitHub. Live OAuth, actual authenticated GitHub transfer and installed desktop testing remain pending.

Phase 10 local evidence: 236 backend/SSH/GitHub tests passed, one Windows-native ACL test skipped on Linux, 158 additional subtests; after adding local PR review/session-binding coverage, focused GitHub suite 25/25 passed. Real local Git bare remote integration, 23 frontend tests, production build, governance, and six Chromium E2E tests passed. First browser run exposed the existing single-use socket rotation after rejection; reran with explicit resubmit after reconnect as required by the transport contract. Validation branch github-agent-validation; main integration and live authenticated repository smoke tests remain review gates.

Phase 10 remote candidate 6f0225fa3fc68770fa49cce8b869ad9b6e1665c9 exposed a legacy Media metadata-order assertion after GitHub skill discovery was added ([media job](https://github.com/tyc9189354-droid/Axon/actions/runs/50651237857/job/156293039648)). Corrected the test to select Media by ID (no runtime code change or weakened assertion). Final local base + SSH + GitHub suite 237 passed, one Windows ACL skip and 158 subtests; optional media suite 27/27 passed including two actual browser tests; frontend 23/23, six core/native-stub Chromium E2E, 15 desktop static/release/updater tests, build and governance passed. Revalidate corrected tree before main.

Phase 11 claim: owner requests code modularization and token-efficient file relationship graph, then verified main integration. Baseline github-agent-validation c45e26de07db4a107e21f7789de08c0e2f1e9693 passed both regression and governance workflows (nine jobs). Lead/session owns targeted backend graph, transport, SSH, trusted processes, GitHub session/skill, frontend native requests, Rust sidecar runtime, related tests, mapping scripts and documentation. Preserve public interfaces and workflow/security semantics. Candidate branch modular-validation.

Phase 11 local validation: backend/SSH/GitHub 237 passed + 158 subtests, one Windows ACL skip on Linux; optional media 25/25 offline tool/graph tests passed; frontend 23/23 and production build passed (existing bundle-size warning); 15 desktop static/release/updater tests, four source-map tests, map freshness and governance passed. Actual local browser run was blocked at launch because the reset environment lacked the Chromium executable; use the required remote browser and native lifecycle gates. The first transport extraction omitted the UUID import; fixed it before the clean full local rerun. Existing specification and wire contract unchanged. Main remains gated on the corrected candidate's nine remote CI jobs.

Phase 11 integrated: main d6f669fcfef423c46cb8a18a146f8ac8201f1701; all nine required candidate jobs passed ([regression](https://github.com/tyc9189354-droid/Axon/actions/runs/50705142150), [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50705142109)).

Phase 12 AX-120 claim: baseline main d6f669fcfef423c46cb8a18a146f8ac8201f1701; Lead/session owns release policy, desktop release script/tests, workflow triggers, governance/docs and regenerated source map. Candidate release-auto-validation. Local desktop static/release/updater suite 20/20 passed including nine release tests; native and remote release evidence pending. Existing v0.1.0-preview.1 must remain unchanged.

AX-080 / AX-120 follow-up (baseline 79427a37afb2f8de77d16ba670c6c9e5258faf23; lead; axon-secure-updater-validation): owner-provisioned desktop-signing environment confirmed with two named secrets, one public verification variable, main-only deployment, owner reviewer and no administrator bypass. Vite 7.3.8 and Tailwind CSS 4.3.5 remove the two npm audit findings (0 vulnerabilities locally); frontend 23/23 and production build passed. Add high/critical audit gates to regression, preview and signed candidate build; validate installer packaging on PRs without publication. Real protected signed candidate and installed cross-version upgrade still pending; no stable release authorized by this evidence.

AX-080 signed packaging follow-up (baseline main b49b5abb35c1d0f21fcd37dcef131760ec0082a8; Lead/Desktop/Security, single session; fix/signed-macos-artifacts; workflow, release staging script, static/ephemeral tests, docs and source map; REVIEW): production run 50756446047 built signed Windows NSIS and macOS DMG, but the macOS bundler warned that no updater-enabled target was selected. Build both app and dmg; require the complete artifact set before upload; preserve independent signature/version verification and protected main-only environment. Local desktop static tests 24/24, artifact layout tests 4/4, and map tests 4/4 passed. Remote PR validation, fresh protected real-key signing run and actual installed version-to-version upgrade remain acceptance gates; AX-080 remains open.

AX-080 verification follow-up: PR signature run 50760423260 passed four layout tests, but Ubuntu 26.04's unrelated Microsoft package feed returned HTTP 403. The combined apt command skipped minisign installation while npm succeeded. Pin the signature, protected verifier, and FFmpeg installation jobs to Ubuntu 24.04 LTS; use its signed Ubuntu archive only with strict update errors and explicit minisign presence. Local desktop static tests 25/25 passed; remote checks must rerun on the corrected SHA. No signature checks relaxed.

Phase 13 claim: remote main 21b6889192432d52b0ecfb1f12a80cf55b32fc66; exact reconstructed tree 243a1a16e962c264e5dd214ff09974c468dfe350. Four parallel worktrees: agent/AX-130 Desktop updater and its control; agent/AX-131 frontend i18n; agent/AX-132 desktop model settings backend; agent/AX-133 independent installer/upgrade QA. Lead owns integration, model settings UI, shared CI/docs/index. Phase 12 latest verified preview publication [50767389042](https://github.com/tyc9189354-droid/Axon/actions/runs/50767389042) and protected signed candidate [50767516988](https://github.com/tyc9189354-droid/Axon/actions/runs/50767516988) passed; actual installed cross-version upgrade and publisher-signed stable release remain open.

Phase 13 local integration: four agent deliveries integrated into one candidate. Local backend/SSH/GitHub regression: 256 passed, one platform-specific skip, 158 subtests. Frontend: 29 tests and production build; Chromium: 9 real browser tests; desktop static: 27 tests; file-map and persistence harness: 4 and 5 tests respectively. Remote exact-tree platform validation is required before main. Native OS vault round-trip, stable signed installed upgrade and real provider/GitHub credentials remain separate acceptance gates.

Phase 13 validation follow-up: the first candidate fc3725c30c9f98da2995e73ac76d7dae8a9b5e13 failed the Windows packaged Reader smoke ([job](https://github.com/tyc9189354-droid/Axon/actions/runs/50772119105/job/156677139069)); initial logs only showed a nonzero client exit. The revised candidate avoids native embedding initialization for a missing/empty offline cache, preserves the successful Reader/artifact gate, bounds the smoke deadline and reports only safe status/audit categories. Focused Reader/Phase 3 suite 42/42 and persistence harness 5/5 passed locally; revalidate exact candidate on both target platforms.

Second candidate a691d810be783fe75b03dec813da062c9c72f441 passed the Reader execution stage rapidly but Windows cleanup reported a locked SQLite file ([job](https://github.com/tyc9189354-droid/Axon/actions/runs/50772773217/job/156679322416)). Close both smoke harness SQLite connection handles explicitly (sqlite3 context managers only manage transactions). Preserve all assertions and require disposable fixture deletion; add handle cleanup regression. Full corrected backend suite 257 passed, one Linux platform skip, 158 subtests.

Phase 13 verified and integrated: exact SHA 7f5043a4bf4d2b15b3e906b1791d5c35f1ce0c77 (tree e66f17acab62f223f1d3b48f7741c53c23d3a442) passed all 13 required jobs: [regression](https://github.com/tyc9189354-droid/Axon/actions/runs/50773099270), [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50773099219), [signature](https://github.com/tyc9189354-droid/Axon/actions/runs/50773099283), [native installers](https://github.com/tyc9189354-droid/Axon/actions/runs/50773099227). Lead performed verified non-force main fast-forward. AX-132 remains REVIEW for native credential-store round-trip; AX-130 and AX-133 completion is within their scoped implementation/harness, not actual in-app signed upgrades.

Phase 14 owner authorizes parallel implementation, exact tested main integration, history and user data preservation. Baseline 7f5043a4bf4d2b15b3e906b1791d5c35f1ce0c77. Worktrees agent/AX-140 (UI and Rust updater), agent/AX-141 (publisher), agent/AX-142 (native upgrade verification), agent/AX-143 (version synchronization). Lead owns CI, documentation and source map. First proposed stable version 0.2.0; no production release until protected signing and actual native acceptance conditions are met.

Phase 14 local handoffs: AX-140 7fc1371 (32 frontend tests, 3 Chromium updater UI tests and 28 desktop static tests); AX-141 4c3500c (18 stable publication fail-closed mock tests); AX-142 7e2e8a8 (10 guard tests and real simulated prior/current sidecar persistence); AX-143 133ed24 (10 version tests). Lead integrated 257 backend tests + 158 subtests (one Windows ACL skip on Linux), frontend build, 28 static, version/publisher/native-plan/baseline suites (43 tests), 6 persistence and 4 map tests. Updated prior static signing-only check to require a separate gated release-write job; upstream jobs retain read-only scope. Exact candidate requires all 13 existing CI jobs plus 6 native signed fixture jobs before main; production-key signing and actual GUI Tauri updater acceptance remain separate gates.

Phase 14 initial remote candidate ec639fe33fa6d9347e0eb0511d716791853947b5: all six real signed-fixture native upgrade jobs passed ([native validation](https://github.com/tyc9189354-droid/Axon/actions/runs/50790599327)); both desktop installer jobs and asset verification passed ([packages](https://github.com/tyc9189354-droid/Axon/actions/runs/50790599133)); governance, signature and seven regression jobs passed. Browser job 156739579829 failed before exercising the update guard: the test did not await asynchronous SSH setup modal dismissal before task composer input (likely inert-composer race). Await actual modal removal and authenticated connection in fixture; preserve pending-approval and rejection assertions. Corrected exact candidate must repeat all nineteen jobs before main.

AX-142 first signed upgrade correction (baseline main b34cf5d4e505c1da535bcc031cc93351ab48f430; Lead/Desktop/Security session, fix/signed-bootstrap-baseline; scope protected workflow, baseline preparation/retrieval, tests, docs/map; REVIEW): protected run 50820824049 passed both signed builds, independent signature verification and macOS native replacement. Windows failed on the old 0.1.0 Reader fixture before replacement (reader_ingest started, deadline). Owner approved a distinct unpublished 0.1.1 baseline using exact Phase 13 source 7f5043a4bf4d2b15b3e906b1791d5c35f1ce0c77, whose offline cache guard is present and whose regression/installer tests passed. Preserve original 0.1.0 artifacts. New manual main-only read-only protected bootstrap workflow verifies both installed payloads, both signatures and exact version; production selects successful ancestral workflow run, rejects other sources, and re-authenticates both stages. Actual version metadata bump tested against historical manifests; production-key baseline and native 0.1.1 to 0.2.0 run remain pending; no GUI updater acceptance asserted.

AX-142 runner follow-up (candidate 79b16b5c9dd21ddf83b0a531903cde70feeb5989; same PR #3, Lead; owner-approved): regression run 50840106964 attempts 1 and 2 both cancelled Tauri shell (macos-latest) before a runner was assigned or any steps executed. All seven other regression jobs, both native installer builds and installed payload smoke tests, distribution verification, governance and signature workflow passed. Pin only the desktop Tauri regression matrix macOS runner to macos-15 (successful installer runner); retain backend macos-latest and all CI steps/timeout/gates. Exact revised candidate must repeat the four PR workflows.

AX-142 second runner follow-up (candidate a8cac93160e2e5bdc5a99c347ca18877edcd0f15; same PR #3, Lead; owner-approved): run 50851022748 passed Tauri shell (macos-15) and six other regression jobs but cancelled Backend and security (macos-latest), job 156947780020, without step records. Installer run 50851022713, governance 50851022912 and signature verification 50851022707 passed. Pin the backend macOS runner to macos-15 as well; retain all test commands, timeouts, platforms and release gates. New exact candidate must pass all four PR workflows before merge; protected bootstrap, native upgrade and actual GUI updater acceptance remain pending.

AX-142 Windows-only channel follow-up (Lead/Desktop/Security, branch `release/windows-stable-channel`, REVIEW; baseline 75adc41b1a5a01cfd01cc8518efb7acaa48c8e4f): owner-approved independent Windows publication. Preserve dual channel and existing 0.1.1 baseline. New protected workflow, Windows manifest validation, native upgrade report gate, source-bound owner GUI acceptance, isolated feed and immutable versioned assets. Remote CI and production acceptance pending.

AX-142 real Windows GUI acceptance follow-up (Lead/Desktop/Security, branch `release/windows-gui-acceptance`, REVIEW; baseline 622f7fd0ac8535e30e4523ee7b1e40315533ddf9): PR #4 merged and first protected Windows run 51074772084 passed real production signatures/native 0.1.1→0.2.0 upgrade/data retention (plan SHA-256 509266d646128b59b07c73578bddfc38cd00b2511ccbdc2a1fc5970d4f6525ad). Publication skipped because no GUI acceptance. Owner authorizes separate disposable GUI test fixtures, actual updater/restart/data retention, and same-run publisher evidence; keep owner acceptance and production key gates unchanged. Hosted GUI execution and publication pending.

AX-142 GUI runner follow-up (Lead/Desktop/Security, PR #5, REVIEW; candidate 153d0f6fe3ab6d045d642720e1468329500ce347): run 51082007691 built and independently authenticated both fixtures, but actual Windows GUI attachment timed out before acceptance. Fix fixture-only WebView environment options and bounded CDP diagnostics. Regression run 51082007427 and installers run 51082007291 each cancelled a macOS job before recorded steps; retain both jobs. All five workflows and production signing/acceptance gates must pass before publication.
