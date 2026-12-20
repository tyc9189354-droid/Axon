# CI and integration plan

## Current gate

The repository initially contains specifications, not runnable backend/frontend/desktop code. [governance.yml](../.github/workflows/governance.yml) runs the standard-library-only [governance checker](../scripts/check_governance.py) on push to main and pull requests (manual dispatch also available). No secrets, cloud models or third-party Python dependencies are required.

Local command: `python3 scripts/check_governance.py` from repository root. It checks required files, basic relative links in governance Markdown, task row structure, known dependency IDs, dependency cycles and readiness consistency. It is not a Markdown parser, security scanner or application test. The specification is not rewritten by the checker.

## Staged gates (planned; activate with corresponding implementation)

| Trigger milestone | Checks | Proposed runners |
| --- | --- | --- |
| AX-010 / AX-011 | uv sync from committed lock, lint/type checks, pytest with MockLLM; path traversal and auth | Linux, Windows |
| AX-012 | install from committed package lock, lint, typecheck, unit tests, frontend build | Linux |
| AX-013 / AX-041 | Rust fmt/clippy/tests, Tauri build prerequisites and process cleanup smoke | Windows, macOS |
| AX-021 / AX-032 | offline checkpoint, API/WS event schema, retry/circuit breaker, HITL/resume/cancel integration | Linux, Windows |
| AX-042 | mocked full workflow and cross-platform regression | Windows, macOS |
| AX-050 | optional media tests in separate opt-in job with mocks; no paid calls by default | Linux |

Commands and dependency pins must be committed by component owners once manifests exist; missing components are not represented as passing test jobs. Real provider tests should be separately approved, budgeted and credential-protected.

## Integration

Run local checks, review diffs and integrate through a PR or authorized checked fast-forward. After CI is enabled and stable, repository owner should configure required checks on main (governance initially, then application checks). Do not bypass failures or assume branch protection is configured. Never expose secrets to fork PRs; use read-only permissions by default. Do not put credentials or artifacts from private workspaces in CI logs. Pin action versions deliberately and review upgrades. Do not report a successful remote run until observed.
