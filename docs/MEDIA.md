# Phase 5 — optional media

The media skill is disabled by default. No media module, prompt, generator or GPU mutex is loaded for ordinary requests. Discovery reads only the manifest, top-level dependency availability and executable readiness. Media is an explicit text-only run, not a background service or automatic model route.

## Enable locally

Install trusted FFmpeg and ffprobe on PATH (H.264/libx264, AAC, libass, zoompan, fonts; Linux also requires libflite). On macOS, the fallback uses the installed say voice; on Windows, Windows PowerShell and System.Speech SAPI. Native voice support depends on installed languages and fonts. A missing prerequisite fails safely instead of downloading software or models.

From repository root:

```sh
cd backend
uv sync --locked --extra media
export AXON_MEDIA_ENABLED=true
# Launch the backend with a fresh SESSION_TOKEN, as described in TOOLS.md.
cd ..
npm ci
npm run build
npm run dev
```

On PowerShell use `$env:AXON_MEDIA_ENABLED = 'true'`. For Tauri, start the shell from an environment containing this flag after synchronizing the optional backend. The native supervisor uses the prepared environment and does not download dependencies. Use the Media checkbox or type `/media A quiet mountain sunrise` in the browser studio. Select Local only for offline execution. The checkbox is scoped to the current session; turn it off for ordinary runs. No document attachments are accepted for media. The server still requires explicit active_skills in the wire request; slash syntax is a frontend convenience.

## Two-tier generation and approval

- Local rendering creates two deterministic abstract procedural PNG keyframes, local speech, a Ken Burns pan/zoom H.264/AAC MP4 and a separate UTF-8 SRT subtitle artifact. It is a concept video, not a text-to-image diffusion model. Local narration/caption is bounded to the first 240 normalized characters (longer requests are truncated); Linux libflite uses an explicit English narration for non-ASCII text while retaining the original caption. OS voices and font coverage differ.
- Optional cloud video: set AXON_MEDIA_VIDEO_MODEL=gemini-omni-1.2-flash and GEMINI_API_KEY in the trusted backend environment. The configured fixed-origin Gemini Interactions endpoint receives only the exact approved bounded user text, after persisted HITL approval. Local-only mode never calls cloud. Reject/cancel means no effect. No retries or URL downloads; a failed or unavailable cloud video falls back to the local pipeline. A remote request already sent may still incur cost even if cancelled or fallback is used. Actual paid provider operation has not been tested.
- A per-event-loop asyncio.Semaphore(1) serializes generation in the single backend process. Native execution uses fixed trusted executables with bounded timeouts, UTF-8 and existing process-tree cleanup. No arbitrary shell or user-controlled command arguments. A unique UUID output directory avoids overwrites; failure/cancellation removes partial outputs. The whole machine is not an OS sandbox; unrelated processes are not governed by this mutex.
- Artifacts are ordinary workspace-relative files in media_outputs/<uuid>/, validated by the graph. JSON WebSocket events carry references only. The viewer fetches authenticated media on demand, verifies type/extension/signature and creates local Blob URLs. No token-bearing URL in the DOM, no autoplay; preview caps 8 MiB image and 32 MiB video/audio. Actual codec support depends on native WebView/browser; download remains available.

## Verification

Core-only tests are still the default; optional tests are separate and require FFmpeg and Chromium.

```sh
cd backend
uv run --locked pytest -q
AXON_MEDIA_ENABLED=true uv run --locked --extra media pytest -q media_tests
# After npm run build and Chromium installation or AXON_CHROMIUM_PATH selection:
AXON_MEDIA_ENABLED=true uv run --locked --extra media pytest -q media_e2e
```

The optional CI job uses Linux with FFmpeg/libflite and real Chromium, actual local render and mock paid provider boundaries; no provider secrets or network charges. Windows/macOS core, Tauri compile and sidecar lifecycle remain separate gates. Native macOS say/Windows SAPI media rendering, actual cloud inference, full desktop GUI, installer and arbitrary code isolation are not certified.
