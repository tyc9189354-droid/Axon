//! Fixed-origin, signed desktop updates. Unsigned preview builds do not check.
use std::sync::{Mutex, atomic::{AtomicBool, Ordering}};
use std::time::Duration;
use serde::Serialize;
use tauri::{Manager, State, WebviewWindow};
use tauri_plugin_updater::{Update, UpdaterExt};

const ENDPOINT: &str = "https://github.com/tyc9189354-droid/Axon/releases/latest/download/latest.json";
const WINDOWS_ENDPOINT: &str = "https://raw.githubusercontent.com/tyc9189354-droid/Axon/windows-stable-feed/latest.json";
fn windows_channel() -> bool {
    cfg!(all(target_os = "windows", target_arch = "x86_64"))
        && option_env!("AXON_WINDOWS_RELEASE_CHANNEL") == Some("1")
}

const ASSET_PREFIX: &str = "https://github.com/tyc9189354-droid/Axon/releases/download/";

fn release_asset() -> Option<&'static str> {
    if cfg!(all(target_os = "windows", target_arch = "x86_64")) {
        Some("Axon-windows-x64.exe")
    } else if cfg!(all(target_os = "macos", target_arch = "aarch64")) {
        Some("Axon-macos-arm64.app.tar.gz")
    } else {
        None
    }
}

fn allowed_channel_asset_url(version: &str, asset: &str, url: &str, windows: bool) -> bool {
    // Stable releases use plain versions matching signed_release.py. Retain
    // the exact, fixed repository and platform asset identity.
    let fields: Vec<_> = version.split('.').collect();
    if fields.len() != 3 || fields.iter().any(|field| field.is_empty()
        || !field.bytes().all(|byte| byte.is_ascii_digit())
        || (field.len() > 1 && field.starts_with('0'))) {
        return false;
    }
    let prefix = if windows { "windows-v" } else { "v" };
    (!windows || asset == "Axon-windows-x64.exe")
        && url == format!("{ASSET_PREFIX}{prefix}{version}/{asset}")
}

fn allowed_asset_url(version: &str, asset: &str, url: &str) -> bool {
    allowed_channel_asset_url(version, asset, url, windows_channel())
}

pub(crate) fn enabled() -> bool {
    option_env!("AXON_SIGNED_UPDATER") == Some("1")
}

#[derive(Clone, Copy, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum InstallPhase {
    #[default]
    Idle,
    Downloading,
    Verifying,
    Installing,
    DownloadFailed,
    InstallFailed,
}

#[derive(Clone, Default, Serialize)]
pub struct Progress {
    phase: InstallPhase,
    received: u64,
    total: Option<u64>,
}

impl Progress {
    fn chunk(&mut self, length: usize, total: Option<u64>) {
        self.received = self.received.saturating_add(length as u64);
        // Content-Length is not guaranteed; never report a fabricated percentage
        // or values over the announced length if a server misreports it.
        self.total = total.filter(|size| *size > 0 && *size >= self.received);
    }
}

#[derive(Default)]
pub struct Pending {
    busy: AtomicBool,
    update: Mutex<Option<Update>>,
    progress: Mutex<Progress>,
}

impl Pending {
    fn phase(&self, phase: InstallPhase) {
        if let Ok(mut progress) = self.progress.lock() {
            progress.phase = phase;
        }
    }

    fn progress(&self) -> Result<Progress, String> {
        self.progress.lock().map(|held| held.clone()).map_err(|_| "Update unavailable.".into())
    }

    fn chunk(&self, length: usize, total: Option<u64>) {
        if let Ok(mut progress) = self.progress.lock() {
            progress.chunk(length, total);
        }
    }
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
    current_version: String,
    version: Option<String>,
}

/// Return only native build identity/capability; this command never accesses
/// the network or creates a pending update.
#[tauri::command]
pub fn update_status(window: WebviewWindow) -> Result<UpdateStatus, String> {
    if !crate::local_main(&window) {
        return Err("Update unavailable.".into());
    }
    Ok(UpdateStatus {
        enabled: enabled(),
        current_version: window.app_handle().package_info().version.to_string(),
        version: None,
    })
}

#[tauri::command]
pub async fn check_update(window: WebviewWindow, pending: State<'_, Pending>) -> Result<UpdateStatus, String> {
    if !crate::local_main(&window) {
        return Err("Update unavailable.".into());
    }
    let current_version = window.app_handle().package_info().version.to_string();
    if !enabled() {
        // Return the native version for the desktop settings UI, but never
        // contact the network or register an unsigned updater.
        return Ok(UpdateStatus { enabled: false, current_version, version: None });
    }
    let _busy = enter(&pending)?;
    if pending.progress()?.phase == InstallPhase::InstallFailed {
        return Err("Restart Axon before trying another update.".into());
    }
    *pending.update.lock().map_err(|_| "Update unavailable.")? = None;
    let updater = window.app_handle().updater_builder()
        .endpoints(vec![(if windows_channel() { WINDOWS_ENDPOINT } else { ENDPOINT }).parse().map_err(|_| "Invalid update endpoint.")?])
        .map_err(|_| "Update unavailable.")?
        .timeout(Duration::from_secs(120))
        .build().map_err(|_| "Update unavailable.")?;
    let update = updater.check().await.map_err(|_| "Cannot check for updates right now.")?;
    let version = if let Some(candidate) = update {
        // Signature verification remains mandatory in Tauri. Also restrict the
        // announced package to this project's GitHub Release assets.
        if !release_asset().is_some_and(|asset| allowed_asset_url(&candidate.version, asset, candidate.download_url.as_str())) {
            return Err("Unexpected update source.".into());
        }
        let version = candidate.version.clone();
        *pending.update.lock().map_err(|_| "Update unavailable.")? = Some(candidate);
        Some(version)
    } else {
        None
    };
    Ok(UpdateStatus { enabled: true, current_version, version })
}

/// A read-only, local-window IPC command; no URL, path, or credential input.
#[tauri::command]
pub fn update_progress(window: WebviewWindow, pending: State<'_, Pending>) -> Result<Progress, String> {
    if !crate::local_main(&window) || !enabled() {
        return Err("Update unavailable.".into());
    }
    pending.progress()
}

#[tauri::command]
pub async fn install_update(window: WebviewWindow, pending: State<'_, Pending>, version: String) -> Result<(), String> {
    if !crate::local_main(&window) || !enabled() {
        return Err("Update unavailable.".into());
    }
    let _busy = enter(&pending)?;
    if pending.progress()?.phase == InstallPhase::InstallFailed {
        return Err("Restart Axon before trying another update.".into());
    }
    // Exact previously checked pending update; no path, URL, or installer args
    // from webview. Reject mismatched version and duplicate install requests.
    let candidate = {
        let mut held = pending.update.lock().map_err(|_| "Update unavailable.")?;
        if held.as_ref().map(|u| u.version.as_str()) != Some(version.as_str()) {
            return Err("Check for updates again.".into());
        }
        held.take().ok_or("Check for updates again.")?
    };
    *pending.progress.lock().map_err(|_| "Update unavailable.")? = Progress {
        phase: InstallPhase::Downloading, ..Progress::default()
    };
    // Tauri verifies the signature and signed version before returning bytes.
    // Keep the sidecar alive when a download or authentication fails. Progress
    // reporting is observational only: no frontend callback can bypass checks.
    let bytes = match candidate.download(
        |length, total| pending.chunk(length, total),
        || pending.phase(InstallPhase::Verifying),
    ).await {
        Ok(bytes) => bytes,
        Err(_) => {
            pending.phase(InstallPhase::DownloadFailed);
            return Err("Download or signature verification failed.".into());
        }
    };
    pending.phase(InstallPhase::Installing);
    // Flush/stop the supervised backend before installation, leaving user data
    // outside the app bundle intact. The renderer requires explicit consent.
    window.app_handle().state::<crate::sidecar::Backend>().stop();
    if candidate.install(bytes).is_err() {
        pending.phase(InstallPhase::InstallFailed);
        return Err("Installation failed. Reopen Axon and try again.".into());
    }
    window.app_handle().restart();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn progress_accumulates_chunks_and_handles_missing_or_incorrect_length() {
        let mut progress = Progress::default();
        progress.chunk(50, Some(100));
        assert_eq!((progress.received, progress.total), (50, Some(100)));
        progress.chunk(20, Some(100));
        assert_eq!((progress.received, progress.total), (70, Some(100)));
        progress.chunk(40, Some(100));
        assert_eq!((progress.received, progress.total), (110, None));
        progress.chunk(1, None);
        assert_eq!((progress.received, progress.total), (111, None));
        progress.received = u64::MAX;
        progress.chunk(1, Some(1));
        assert_eq!((progress.received, progress.total), (u64::MAX, None));
    }

    #[test]
    fn only_expected_version_and_platform_asset_are_accepted() {
        let asset = "Axon-windows-x64.exe";
        let url = format!("{ASSET_PREFIX}v1.2.3/{asset}");
        assert!(allowed_channel_asset_url("1.2.3", asset, &url, false));
        let windows_url = format!("{ASSET_PREFIX}windows-v1.2.3/{asset}");
        assert!(allowed_channel_asset_url("1.2.3", asset, &windows_url, true));
        assert!(!allowed_channel_asset_url("1.2.3", asset, &url, true));
        assert!(!allowed_channel_asset_url("1.2.3", asset, &windows_url, false));
        assert!(!allowed_asset_url("1.2.4", asset, &url));
        assert!(!allowed_asset_url("1.2.3", "Axon-macos-arm64.app.tar.gz", &url));
        assert!(!allowed_asset_url("1.2.3", asset, &format!("{url}?x=1")));
        assert!(!allowed_asset_url("1.2.3-preview", asset, &url));
    }

    #[test]
    fn overlapping_operations_are_rejected_and_busy_guard_releases() {
        let pending = Pending::default();
        let guard = enter(&pending).expect("first operation");
        assert!(enter(&pending).is_err());
        drop(guard);
        assert!(enter(&pending).is_ok());
    }
}
