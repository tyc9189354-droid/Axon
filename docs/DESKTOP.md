# Desktop shell — AX-013

Phase 1 establishes a minimal Tauri v2 desktop host for the frontend mock. It does not start or connect to the Python backend, allocate a session port or token, expose native plugins, create a tray icon, produce signed installers, or manage worker process trees. Those features have separate acceptance gates in AX-041 and AX-042. The initial bundle identifier (`com.axon.studio`) and version (`0.1.0`) are provisional development values, not a release identity.

## Prerequisites and commands

Before a native build, install the [Tauri v2 prerequisites](https://v2.tauri.app/start/prerequisites/) and a stable Rust toolchain (Rust/Cargo). Windows requires the MSVC C++ build tools, Windows SDK and WebView2 runtime; macOS requires Xcode Command Line Tools. Linux contributors need a WebKitGTK 4.1 development environment and the packages specified for their distribution. Use Node.js/npm compatible with the frontend manifest. Python/uv is not invoked by this shell yet.

Run the following from the repository root after installing frontend dependencies (`npm ci` when a committed lockfile is available, otherwise `npm install`):

```sh
# If Tauri CLI is available as a frontend development dependency:
npm run tauri -- dev
npm run tauri -- build --no-bundle

# Or install a compatible Tauri v2 Cargo CLI, then use it instead:
cargo install tauri-cli --version '^2.0.0' --locked
cargo tauri dev
cargo tauri build --no-bundle

# Independent native compilation smoke check:
npm run build
cargo check --manifest-path src-tauri/Cargo.toml

# Static checks (stdlib only, no Rust/Node required):
python3 -m unittest discover -s src-tauri/tests -v
```

The [Tauri CLI documentation](https://v2.tauri.app/reference/cli/) explains the CLI alternatives. Tauri development opens `http://localhost:1420` using `npm run dev`; production builds compile `../dist` after `npm run build`, as declared in [tauri.conf.json](../src-tauri/tauri.conf.json). Bundling is disabled until cross-platform packaging and signing have explicit acceptance criteria.

## Security boundaries

- The main window's explicit [capability](../src-tauri/capabilities/main.json) contains zero native permissions and no remote URL rules. No Rust IPC commands, Tauri plugins, shell execution, global Tauri JavaScript object or native filesystem bridge are registered.
- Production CSP allows only self-hosted scripts and connections, self-hosted fonts, local/data/blob images and inline styles for UI layout. No remote scripts, frames, objects, or form submission. The dev CSP separately permits the local Vite development server and refresh scripts. See [Tauri capability documentation](https://v2.tauri.app/security/capabilities/).
- Phase 4 must deliberately design authenticated loopback-only communication, dynamic port handling, session token exchange, startup checks and process-tree lifetime before relaxing any permissions or connection policy. Tokens must never be committed or logged, and exposing cloud keys to the webview is prohibited.
- A restricted shell capability is not an OS sandbox for future Python subprocesses; test process isolation, closure and cancellation independently.

## Test evidence and limitations

The five static checks in [test_shell_config.py](../src-tauri/tests/test_shell_config.py) cover the frontend hook/URL/dist contract, local-only empty capability, basic CSP restrictions, lack of plugins and presence/headers of the original PNG/ICO icon assets. These passed on the development host with Python 3.12. No native compile, launch or Windows/macOS smoke test was possible locally because `cargo` and `rustc` were not installed (`cargo check ...`: exit 127). A Cargo lockfile could not be generated. Remote [Phase 1 CI](https://github.com/tyc9189354-droid/Axon/actions/runs/50569682981) ran the five static tests and cargo check with custom-protocol successfully on Windows and macOS. Native launch, bundling and installer verification remain out of scope; Cargo.lock is still not committed (CI resolves dependencies during compilation). Generate and review it on a Rust-capable development host before release.
