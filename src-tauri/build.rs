fn main() {
    // Generate and enforce the manifest for the application IPC commands.
    let attributes = tauri_build::Attributes::new()
        .app_manifest(tauri_build::AppManifest::new().commands(&["backend_connection", "update_status", "check_update", "install_update", "update_progress"]));
    tauri_build::try_build(attributes).expect("failed to build Axon shell");
}
