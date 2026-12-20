#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // Phase 1 exposes no custom IPC commands or shell/filesystem plugins.
    // Backend launch, session token delivery, and process-tree cleanup are
    // deliberately deferred to AX-041 after the backend protocol is ready.
    tauri::Builder::default()
        .run(tauri::generate_context!())
        .expect("failed to start Axon desktop shell");
}
