#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod sidecar;
mod updater;

use tauri::{Manager, RunEvent, State, WebviewWindow, WindowEvent};

/// Gate native commands to the trusted local main renderer.
pub(crate) fn local_main(window: &WebviewWindow) -> bool {
    if window.label() != "main" {
        return false;
    }
    let Ok(url) = window.url() else { return false };
    if !url.username().is_empty() || url.password().is_some() {
        return false;
    }
    match (url.scheme(), url.host_str(), url.port()) {
        ("tauri", Some("localhost"), None) | ("http", Some("tauri.localhost"), None) => true,
        // The exact Vite origin is trusted only in a debug build.
        ("http", Some("localhost"), Some(1420)) => cfg!(debug_assertions),
        _ => false,
    }
}

#[tauri::command]
fn backend_connection(window: WebviewWindow, backend: State<'_, sidecar::Backend>) -> Result<sidecar::Connection, String> {
    if !local_main(&window) {
        return Err("Native connection unavailable.".to_owned());
    }
    backend.connection().map_err(str::to_owned)
}

fn main() {
    let mut builder = tauri::Builder::default();
    if updater::enabled() {
        builder = builder.plugin(tauri_plugin_updater::Builder::new().build());
    }
    builder.manage(updater::Pending::default())
        .setup(|app| {
            let resources = app.path().resource_dir()?;
            let data = app.path().app_data_dir()?;
            app.manage(sidecar::Backend::launch(resources, data));
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![backend_connection, updater::update_status, updater::check_update, updater::install_update, updater::update_progress])
        .on_window_event(|window, event| {
            if window.label() == "main" && matches!(event, WindowEvent::CloseRequested { .. }) {
                if let Some(backend) = window.try_state::<sidecar::Backend>() {
                    backend.stop();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("failed to initialize Axon desktop shell")
        .run(|app, event| {
            // ExitRequested also covers application quit without a window event.
            if matches!(event, RunEvent::ExitRequested { .. } | RunEvent::Exit) {
                if let Some(backend) = app.try_state::<sidecar::Backend>() {
                    backend.stop();
                }
            }
        });
}
