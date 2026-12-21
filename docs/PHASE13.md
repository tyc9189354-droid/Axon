# Phase 13 — desktop experience and persistence

The desktop keeps its local-first provider policy and v1.6 wire protocol. This phase does not grant new remote execution, publish a signed stable version, or alter the installed application identifier/user-data path.

## Model settings

Open **Models** in the installed desktop. A local OpenAI-compatible endpoint and model name are optional; enter both or clear both. The detector checks only fixed loopback ports for Ollama, LM Studio and llama-server, and is not a model inference or readiness test. No model download, paid request, or external service connection takes place when opening the panel. The optional media provider keeps its existing separate environment configuration.

The backend is responsible for the trusted endpoint rules. API keys are submitted only through the authenticated loopback API, not returned in responses, not placed in browser storage, and not logged. Native OS credential storage is required for saving; an unavailable credential store causes an explicit failure. Changing the local endpoint does not silently forward an existing key to a different endpoint. A blank secret field keeps the secret unless its endpoint changes; choose the clear checkbox to remove it. Saved configuration applies on the next desktop launch; do not restart while tasks are active.

The existing developer environment configuration remains supported. Actual Gemini and local inference availability require the owner's configured provider and remain separate acceptance checks. No real provider credentials are used in CI.

## Language

The interface supports English and Traditional Chinese. System preference is the default; choose either language manually from the toolbar. Only the locale preference is stored locally by the renderer. Source code, model responses, names and file paths are preserved rather than translated.

## Update

The protected signed workflow must verify signed final update bytes and version metadata using the configured Tauri key. The current preview remains an unsigned Windows / ad-hoc signed macOS release, and cannot install signed updates automatically. The first signed version must be manually installed. Retain historical release assets and user-data paths; no preview tag is overwritten. See [UPDATER.md](UPDATER.md) and [RELEASE.md](RELEASE.md).

## Acceptance on supported native devices

The installer workflow performs two backend launches using the same disposable data directory and HOME after staging and after installing/extracting the native payload. It verifies the existing project/document bytes, Reader checkpoint + artifact, database integrity and audit entries, SSH keys and onboarding status, fresh session token and graceful shutdown. A separately trusted older runtime can be provided to the smoke harness using `--previous-runtime` to test backend schema compatibility. This does not test the native updater installer and must not be represented as an installed version-to-version upgrade.

For real cross-version verification on clean supported Windows x64 and macOS Apple Silicon devices: install a signed test baseline, create an isolated fixture workspace and SSH profile, and verify the later signed build's update notice, user approval, signature verification, native install and restart. Verify data and key continuity, rejected tampering/wrong-key/downgrade, interrupted download and installer failure recovery. Do not publish a stable manifest until both platforms' installed tests and remaining owner release gates pass. Never use a real user's data for disposable QA.

No new production signing passwords, private keys, or third-party provider keys are needed for offline checks.
