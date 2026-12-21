# Desktop installation (Phase 7 preview)

Axon must be installable without a terminal, Python, uv, Node or Rust on the user's machine. Native packaging and installed-payload smoke tests passed on hosted Windows x64 and macOS Apple Silicon runners. This remains an unsigned preview, not a production-signed clean-device certification. Do not describe developer builds or Actions source checks as downloadable installers.

## Intended installer distribution

- Windows x64: NSIS `.exe`, current-user installation without requiring an administrator for the app itself. A missing WebView2 dependency may require the installer to download Microsoft's runtime.
- macOS 14+ Apple Silicon: architecture-specific `.dmg`, drag Axon to Applications.
- No dependencies are downloaded at Axon startup. The native bundle includes a relocatable managed Python 3.12 distribution, the exact locked wheel dependencies and Axon backend. No development/optional media dependency or model weights are included.
- A clean download does not need a shell. First launch starts the bundled loopback service and the SSH wizard. OpenSSH Client/Server installation and account/firewall authorization remain OS-guided; GitHub remains optional.
- Runtime user workspace/state is outside the application bundle, under Tauri's per-user app data path. SSH identities use the existing dedicated app directory. Do not copy local user data, credentials, models or dev environments into the installer.
- Model providers require their own setup; model weights, local inference server, optional media binaries, OS SSH server, signing certificates and notarization are not provisioned by the current preview.
- Unsigned Windows/macOS preview packages may produce OS security warnings. A production release requires code signing and macOS notarization, clean-device install/uninstall tests, and a release policy. Do not instruct users to disable platform security.

## Build and verification (maintainers only)

The separate `desktop-installers.yml` CI builds actual native packages on two supported OS/architecture runners, prepares a portable Python runtime using uv's managed distribution, exports locked dependencies with hashes, installs binary wheels into the staged runtime, checks imports, and launches the staged backend from an unrelated directory with an empty PATH. It tests authenticated readiness, per-user database creation and shutdown without system Python. It additionally runs the backend from the installed Windows payload and from the app copied out of the mounted macOS disk image. A distribution job validates both files and prepares SHA-256 sums. The automatic commit-SHA policy in release/preview.json enables publication for each main push head only after both installers and the exact source SHA's main-push regression, governance and updater-signature verification workflows succeed. It creates a draft with both assets and checksums, then publishes as an unsigned prerelease; existing releases/tags are never overwritten. Validation branches cannot publish. See [GitHub Releases](https://github.com/tyc9189354-droid/Axon/releases) for direct .exe/.dmg downloads. Every release uses v<base-version>-preview.g<full-commit-sha> and exact source provenance; the installed app retains its base native version until a separately versioned stable build. A newer main push does not cancel or invalidate a passing ancestor; commits removed from main history are rejected. Rerun the failed publication job after resolving a failed check or transient timeout. An interrupted draft requires maintainer review; no automated deletion or overwrite.

For local maintainers on the selected native OS, use the same commands as the workflow. Use `tauri.installer.conf.json` to enable bundling only for the installer build; existing development commands remain supported. The preview gate is not a signed release or certification of installation on a clean user desktop.

Intel macOS is not supported by this preview: native packaging test exposed missing x86_64 wheels for cryptography 51.0.1; the locked LanceDB and ONNX Runtime versions also provide only arm64 macOS wheels. A separate dependency compatibility review and native test matrix is required for Intel, rather than treating the failed build as passing. Windows ARM64 is not tested.

## Automatic updates (signed candidate gate)

The unsigned preview does not auto-install updates. A secure automatic updater requires a separately provisioned updater signing key, embedded public verification key, signed platform-specific update artifacts, signed release metadata and clean-device upgrade/rollback checks. The private key belongs in protected repository secrets, never in source or public release artifacts. OS code signing and Apple notarization are separate requirements.

See [UPDATER.md](UPDATER.md) for the gated candidate implementation and [RELEASE.md](RELEASE.md) for formal release prerequisites.
