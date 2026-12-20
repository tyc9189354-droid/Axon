//! Fixed-origin, signed desktop updates. Unsigned preview builds do not check.
use std::sync::{Mutex, atomic::{AtomicBool, Ordering}};
use std::time::Duration;
use serde::Serialize;
use tauri::{Manager, State, WebviewWindow};
use tauri_plugin_updater::{Update, UpdaterExt};

const ENDPOINT: &str = "https://github.com/tyc9189354-droid/Axon/releases/latest/download/latest.json";
const ASSET_PREFIX: &str = "https://github.com/tyc9189354-droid/Axon/releases/download/";

pub(crate) fn enabled() -> bool {
    option_env!("AXON_SIGNED_UPDATER") == Some("1")
}

#[derive(Default)]
pub struct Pending {
    busy: AtomicBool,
    update: Mutex<Option<Update>>,
}

struct Busy<'a>(&'a AtomicBool);
impl Drop for Busy<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::Release);
    }
}

fn enter(pending: &Pending) -> Result<Busy<'_>, String> {
    pending.busy.compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire)
        .map(|_| Busy(&pending.busy)).map_err(|_| "An update operation is already running.".into())
}

#[derive(Serialize)]
pub struct UpdateStatus {
    enabled: bool,
    version: Option<String>,
}

#[tauri::command]
pub async fn check_update(window: WebviewWindow, pending: State<'_, Pending>) -> Result<UpdateStatus, String> {
    if !crate::local_main(&window) {
        return Err("Update unavailable.".into());
    }
    if !enabled() {
        return Ok(UpdateStatus { enabled: false, version: None });
    }
    let _busy = enter(&pending)?;
    *pending.update.lock().map_err(|_| "Update unavailable.")? = None;
    let updater = window.app_handle().updater_builder()
        .endpoints(vec![ENDPOINT.parse().map_err(|_| "Invalid update endpoint.")?])
        .map_err(|_| "Update unavailable.")?
        .timeout(Duration::from_secs(120))
        .build().map_err(|_| "Update unavailable.")?;
    let update = updater.check().await.map_err(|_| "Cannot check for updates right now.")?;
    let version = if let Some(candidate) = update {
        // Signature verification remains mandatory in Tauri. Also restrict the
        // announced package to this project's GitHub Release assets.
        if !candidate.download_url.as_str().starts_with(ASSET_PREFIX) {
            return Err("Unexpected update source.".into());
        }
        let version = candidate.version.clone();
        *pending.update.lock().map_err(|_| "Update unavailable.")? = Some(candidate);
        Some(version)
    } else {
        None
    };
    Ok(UpdateStatus { enabled: true, version })
}

#[tauri::command]
pub async fn install_update(window: WebviewWindow, pending: State<'_, Pending>, version: String) -> Result<(), String> {
    if !crate::local_main(&window) || !enabled() {
        return Err("Update unavailable.".into());
    }
    let _busy = enter(&pending)?;
    // Exact previously checked pending update; no path, URL, or installer args
    // from webview. Reject mismatched version and duplicate install requests.
    let candidate = {
        let mut held = pending.update.lock().map_err(|_| "Update unavailable.")?;
        if held.as_ref().map(|u| u.version.as_str()) != Some(version.as_str()) {
            return Err("Check for updates again.".into());
        }
        held.take().ok_or("Check for updates again.")?
    };
    // Tauri verifies the signature and signed version before returning bytes.
    // Keep the sidecar alive when a download or authentication fails.
    let bytes = candidate.download(|_, _| {}, || {}).await
        .map_err(|_| "Download or signature verification failed.")?;
    candidate.verify(&bytes).map_err(|_| "Update signature verification failed.")?;
    // Flush/stop the supervised backend before installation, leaving user data
    // outside the app bundle intact. The renderer requires explicit consent.
    window.app_handle().state::<crate::sidecar::Backend>().stop();
    candidate.install(bytes).map_err(|_| "Installation failed. Reopen Axon and try again.")?;
    window.app_handle().restart();
}
