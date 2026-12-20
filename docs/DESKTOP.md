# Desktop shell — AX-013 / AX-041

Phase 4 implements a developer desktop host, not a signed or self-contained installer. It starts the prepared Python runtime through uv, supplies a session token to the local renderer, supervises the backend and stops on close. The default developer bundle remains disabled; see [INSTALLER.md](INSTALLER.md) for the separate installer preview workflow.

## Prerequisites and launch

Install Python 3.12, uv on PATH, Node.js 22.12+ (CI uses 24), stable Rust and the native [Tauri v2 prerequisites](https://v2.tauri.app/start/prerequisites/): Windows MSVC/SDK/WebView2; macOS Xcode command-line tools; Linux WebKitGTK development libraries. The backend must be synchronized deliberately before launch. Development from repository root:

```sh
cd backend
uv sync --locked
cd ..
npm ci
npm run tauri -- dev
```

The Rust supervisor runs `uv run --locked --no-sync python -m app.sidecar` from the trusted checkout backend directory, with UV_OFFLINE=true, UV_PYTHON_DOWNLOADS=never and PYTHONUTF8=1. It will not silently install dependencies or start a mock provider. The developer can set trusted absolute AXON_BACKEND_DIR and AXON_UV_PATH when running from a relocated executable; no renderer-controlled path or command. Set local model or Gemini configuration in the backend process environment if real inference is wanted (see [CORE.md](CORE.md)). Missing providers fail closed.

```sh
npm run build
cargo check --manifest-path src-tauri/Cargo.toml --features custom-protocol
cargo test --manifest-path src-tauri/Cargo.toml --bin axon --features custom-protocol
python3 -m unittest discover -s src-tauri/tests -v
```

The browser dev UI connects manually to a loopback backend. The desktop renderer polls the native backend_connection command while the supervisor is starting, up to a bounded deadline. Startup failure is sanitized; fix the prepared backend and relaunch the native application. The session token is generated afresh, not stored or passed in a command-line argument.

## Native lifecycle and security

- Python binds the actual 127.0.0.1 port 0 listener and emits one bounded JSON readiness line after Uvicorn startup, not a release/rebind address. Rust verifies the port with an authenticated direct loopback request before publishing the connection. Session token 32 random bytes encoded as hex, available solely through the local main-window IPC command. No cloud key sent to webview.
- Local main capability only allow-backend-connection, no shell/filesystem plugin, global Tauri object or remote permissions. Production CSP permits only local assets, IPC and loopback WebSocket/HTTP; local Monaco workers, fonts and safe blob downloads. No external script loader. Dev origin is localhost:1420.
- Parent pipes are held by Rust; EOF triggers Python graceful shutdown and cancellation of active graph jobs. Windows Job Object and Unix process group supervise normal descendants; Rust waits 12 seconds then force-kills the owned group if necessary. Python has 8s graceful shutdown setting. No OS isolation for hostile user-code execution; on Unix forcibly detached process groups or abrupt SIGKILL can evade group cleanup, so general arbitrary tools remain disabled.
- A normal WebSocket disconnect is not cancellation; explicit cancellation or native close stops active tasks. Session token is held in renderer memory; state restored via known thread UUID (no thread-list API). Reconnecting does not replay actions.
- Native prerequisite checks are developer launch checks, not a full installer/tray/auto-update system. Cargo.lock is not yet committed (Rust unavailable on local implementation host); native GUI launch and package/signing still require explicit tests.

Native unit tests launch a real Python HTTP server and a descendant listener to verify authenticated readiness, EOF shutdown and force-stop; the Python backend tests also invoke the actual sidecar entry point and verify its pipe-driven stop. Native tests do not imply a GUI launch or packaging certification.
