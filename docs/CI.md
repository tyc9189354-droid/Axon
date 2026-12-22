# CI and integration plan

## Current gate

The repository has Phase 1 foundations, Phase 2 runtime core, Phase 3 tools/transport Phase 4 desktop/frontend and Phase 5 optional media. [governance.yml](../.github/workflows/governance.yml) runs the standard-library-only [governance checker](../scripts/check_governance.py) on push to main and pull requests (manual dispatch also available). No secrets, cloud models or third-party Python dependencies are required.

Local command: `python3 scripts/check_governance.py` from repository root. It checks required files, basic relative links in governance Markdown, task row structure, known dependency IDs, dependency cycles and readiness consistency. It is not a Markdown parser, security scanner or application test. The specification is not rewritten by the checker.

[phase1.yml](../.github/workflows/phase1.yml) runs locked uv pytest across backend/security and Phase 2 graph, model and skill tests on Linux, Windows and macOS, locked npm test/typecheck/build on Linux, and frontend build + desktop static checks + cargo check and native Rust sidecar tests on Windows/macOS, plus real browser E2E on Linux and optional Linux media generation/Chromium tests (FFmpeg/libflite, no paid calls). It also runs on Phase 1 through Phase 5 and SSH validation branches before integration. Native compilation is distinct from desktop runtime or packaging certification. Cargo.lock is pending generation on a Rust-capable development host. Candidate c373984df5d8be2c3e2a548feac7737abccc9784 passed all [Phase 1 jobs](https://github.com/tyc9189354-droid/Axon/actions/runs/50569682981) and [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50569682939).

Candidate 0ee747f1ddcd3becf75a8e64b1ca3e715400729e passed all five [Phase 2 regression jobs](https://github.com/tyc9189354-droid/Axon/actions/runs/50570702037) and [governance CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50570702014). Both backend platforms passed 86 tests and 158 subtests; frontend tests/build and Windows/macOS desktop static tests and cargo checks passed.

Phase 3 initial candidate failed six macOS WebSocket teardown tests; the actual lifecycle was corrected (structured ASGI task cancellation; no tests skipped). Corrected candidate cbe348eb88fa800efcc3e761611270c95dbfe886 passed all six regression jobs and governance: [Phase 3 regression CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50571809944) and [governance CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50571809956). Linux, Windows and macOS each ran 174 backend tests and 158 subtests; macOS reported five PyMuPDF SWIG deprecation warnings, not failures. Frontend four tests/build and Windows/macOS desktop five static checks plus cargo check passed.

Phase 4 full candidate 495a398992a43f8fc02a11f63f5162ec732c4b23 passed all [seven regression jobs](https://github.com/tyc9189354-droid/Axon/actions/runs/50633268888) and [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50633268849). Each backend platform passed 177 tests and 158 subtests (macOS five dependency deprecation warnings); frontend 11 tests and typechecked production build, actual Chromium E2E 3 tests, Windows/macOS six static tests and three native lifecycle tests each plus cargo check passed, with no skipped tests. Preliminary native macOS fixture timed out due to suspected reverse DNS; explicit numeric loopback bind fixed it without widening timeouts. Real browser QA also caught and fixed an unbound native fetch call. Native GUI startup, package/install and actual model services remain outside this gate.

Phase 5 candidate 8b4b9b2b201535672b9559f352b783c6a5f79f2f passed all [eight regression jobs](https://github.com/tyc9189354-droid/Axon/actions/runs/50634518229) and [governance](https://github.com/tyc9189354-droid/Axon/actions/runs/50634518182). Each backend platform 177 tests + 158 subtests (macOS five dependency deprecation warnings), frontend 15 tests/build, core browser 3 tests, optional media 27 tests including 2 actual browser tests, both native platforms six static checks + three lifecycle tests each and cargo check passed; no skips. Real offline generation tested on Linux (FFmpeg/libflite); mock paid boundary only, not a production provider or native GUI certification.

Local commands are documented in [README.md](../README.md) and [DESKTOP.md](DESKTOP.md). No providers or paid models are called.

SSH onboarding adds a separate runtime/API test step on the three backend platform jobs and a packaged-browser native-IPC-stub test on Linux; real local Ed25519 generation, native OpenSSH config/key validation and opt-in persistence, no live GitHub or server configuration changes.

## Staged gates (extend as corresponding implementation lands)

| Trigger milestone | Checks | Proposed runners |
| --- | --- | --- |
| AX-010 / AX-011 | Implemented offline pytest with uv lock; later add lint/type checks, MockLLM and protected transport | Linux, Windows |
| AX-012 | Implemented npm ci, typecheck, model tests, frontend build; later add UI regression | Linux |
| AX-013 / AX-041 | Static config, native compile and sidecar process lifecycle tests; GUI launch remains future | Windows, macOS |
| AX-021 / AX-030 / AX-031 / AX-032 | Offline checkpoint, retry/circuit breaker, skill isolation and HITL/resume; authenticated API/WS, Reader and Coder tests in Phase 3 | Linux, Windows, macOS |
| AX-042 | real browser/MockLLM backend E2E and native lifecycle/back-end regression | Linux, Windows, macOS |
| AX-050 | Implemented opt-in media job with real local render, mocked cloud/HITL, browser preview/download and session isolation; no paid calls | Linux |

Commands and dependency pins must be committed by component owners once manifests exist; missing components are not represented as passing test jobs. Real provider tests should be separately approved, budgeted and credential-protected.

## Integration

Run local checks, review diffs and integrate through a PR or authorized checked fast-forward. After CI is enabled and stable, repository owner should configure required checks on main (governance initially, then application checks). Do not bypass failures or assume branch protection is configured. Never expose secrets to fork PRs; use read-only permissions by default. Do not put credentials or artifacts from private workspaces in CI logs. Pin action versions deliberately and review upgrades. Do not report a successful remote run until observed.

Phase 10 extends github_tests on all three backend runners with real temporary Git bare repositories, branch/commit/push/merge conflicts, validation and one-shot graph approval against mocked GitHub PR/Actions APIs. Browser github_e2e checks explicit natural-language activation and rejection/approval through production frontend. No real GitHub access or model-provider calls are made.

Phase 11 governance runs the source-map unit tests and `python scripts/code_map.py --check`. Source and generated indexes must be committed together. Existing cross-platform, browser, native sidecar, SSH, GitHub and optional media gates remain unchanged.

Phase 12 gates each automatic unsigned preview on the exact main push head passing regression, governance and updater-signature verification, plus both installed-payload smoke checks and verified distribution assets. Separate SHA-scoped publication concurrency avoids replacing other commits’ pending jobs. The tag is deterministic per SHA; validation branches never publish.

Frontend, preview package and protected signed candidate jobs fail on high/critical npm audit findings. Installer packaging also runs on pull requests against main, without publishing. The release-write gate still applies only to main pushes; signed candidate preparation remains protected and manual.

Protected signed macOS builds require both app and dmg targets. Per-platform artifact checks reject absent, empty, duplicate or unsigned expected payloads before upload; separate minisign checks still validate bytes and signed version before staging. The PR signature test workflow adds synthetic filesystem regression fixtures and retains ephemeral real-key signature rejection tests.

CI package-installation jobs for minisign and FFmpeg use Ubuntu 24.04 and the signed Ubuntu archive only, with strict APT errors; unrelated third-party repositories caused an HTTP 403 on the Ubuntu 26.04 runner. The minisign steps explicitly check the verifier is installed before testing or staging. Package signature validation remains enabled.

Phase 13 extends installer smoke to cover two launches with the same isolated data directory and authenticated checkpoint/artifact, SSH identity and audit preservation. Governance runs the new preservation guard tests; regression runs model settings backend tests and desktop-stub browser language/settings checks. The phase13-validation branch cannot publish previews or access signing secrets. Cross-version native GUI acceptance is separate.

Phase 14 introduces the branch-only [native upgrade fixture workflow](../.github/workflows/phase14-native-upgrade.yml) (disposable test keys, two real builds per platform, independent signature verification and native replacement/data test), plus protected stable publishing on main after exact commit evidence. See [PHASE14.md](PHASE14.md). No production credentials or release writes in branch validation.

For first signed stable publication only, the manual main-only Axon signed bootstrap baseline workflow creates an unpublished 0.1.1 from reviewed Phase 13 source and independently verifies both signed payloads after installed smoke tests. It cannot write Releases. Production selects only its verified successful ancestral main run and still authenticates both stages and requires Windows and macOS native replacement/real checkpoint evidence. The initial 0.1.0 candidate remains preserved; it is not the bootstrap selection.

The Tauri native regression matrix explicitly uses macos-15 after two unassigned macos-latest runner cancellations in PR #3; Windows and the backend platform matrix are unchanged. This pins infrastructure only: compile-check, lifecycle tests, static desktop checks, and publication gates remain mandatory.

The backend and security macOS regression runner is likewise pinned to macos-15 after PR #3 run 50851022748 cancelled the macos-latest backend job without step records; the revised Tauri macos-15 job and the other six regression jobs passed. All backend commands, matrix platforms, timeouts, and gates remain unchanged.

### Independent Windows signed stable channel

[Windows release procedure](WINDOWS_RELEASE.md) defines the protected main-only workflow. Windows publishing requires all Windows and common regression jobs, signature verification, governance, independent signature verification and native upgrade/retention report, plus owner-confirmed real GUI update acceptance for the exact main SHA. Ordinary PR checks and the existing dual-platform publication gates remain intact.

### Windows real GUI acceptance

The independent Windows workflow `windows-gui-upgrade.yml` runs on pull requests and as a reusable job in protected main Windows publication. It builds isolated, freshly signed fixtures (no secrets), independently verifies signed bytes/versions, and requires actual Windows WebView2 updater UI, refusal of tampered and mismatched signed versions, interrupted downloads, automatic executable replacement and restart, wrong-channel/downgrade rejection, and retained data. Same-run exact-source GUI report and plan hash are mandatory in the Windows publisher, not a substitute for production signing or owner acceptance. See [Windows release procedure](WINDOWS_RELEASE.md).
