fn main() {
    // Generate and enforce the manifest for the single application IPC command.
    let attributes = tauri_build::Attributes::new()
        .app_manifest(tauri_build::AppManifest::new().commands(&["backend_connection"]));
    tauri_build::try_build(attributes).expect("failed to build Axon shell");
}
