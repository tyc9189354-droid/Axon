//! Trusted packaged and prepared-development command construction.
use serde::Deserialize;
use std::{env, ffi::OsStr, io, path::{Path, PathBuf}, process::{Command, Stdio}};

fn trusted_path(name: &str, fallback: impl FnOnce() -> PathBuf) -> io::Result<PathBuf> {
    let selected = env::var_os(name).map(PathBuf::from).unwrap_or_else(fallback);
    if !selected.is_absolute() {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "absolute path required"));
    }
    selected.canonicalize()
}

pub(super) fn executable_in_path(name: &OsStr) -> Option<PathBuf> {
    env::var_os("PATH").and_then(|paths| {
        env::split_paths(&paths)
            .filter(|path| path.is_absolute())
            .map(|dir| dir.join(name))
            .find_map(|file| {
                let resolved = file.canonicalize().ok()?;
                resolved.is_file().then_some(resolved)
            })
    })
}

fn backend_dir() -> io::Result<PathBuf> {
    let root = trusted_path("AXON_BACKEND_DIR", || {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../backend")
    })?;
    if !root.join("app/sidecar.py").is_file()
        || !root.join("pyproject.toml").is_file()
        || !root.join("uv.lock").is_file()
    {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "backend not prepared"));
    }
    Ok(root)
}

fn uv_executable() -> io::Result<PathBuf> {
    if env::var_os("AXON_UV_PATH").is_some() {
        return trusted_path("AXON_UV_PATH", PathBuf::new);
    }
    let executable = if cfg!(windows) { "uv.exe" } else { "uv" };
    executable_in_path(OsStr::new(executable))
        .ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "uv not available"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RuntimeManifest {
    format: u8,
    python: PathBuf,
}

fn packaged_command(root: &Path, data: &Path) -> io::Result<Command> {
    let root = root.canonicalize()?;
    let manifest: RuntimeManifest = serde_json::from_slice(&std::fs::read(root.join("manifest.json"))?)
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid runtime manifest"))?;
    if manifest.format != 1 || !manifest.python.starts_with("python")
        || manifest.python.components().any(|part| !matches!(part, std::path::Component::Normal(_))) {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "invalid runtime executable"));
    }
    let executable = root.join(&manifest.python).canonicalize()?;
    let bootstrap = root.join("bootstrap.py").canonicalize()?;
    if !executable.starts_with(&root) || !bootstrap.starts_with(&root)
        || !executable.is_file() || !bootstrap.is_file() || !data.is_absolute() {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "invalid runtime layout"));
    }
    std::fs::create_dir_all(data)?;
    let mut command = Command::new(executable);
    command.current_dir(data).args(["-I", "-B", "-u"]).arg(bootstrap)
        .env("AXON_DESKTOP_DATA_DIR", data)
        .env("AXON_BUILD_SHA", option_env!("AXON_BUILD_SHA").unwrap_or(""));
    Ok(command)
}

pub(super) fn make_command(token: &str, resources: &Path, data: &Path) -> io::Result<Command> {
    let package = resources.join("installer-runtime");
    let mut command = if package.exists() {
        // A damaged bundle fails closed instead of falling back to arbitrary PATH.
        packaged_command(&package, data)?
    } else {
        if !cfg!(debug_assertions) && (env::var_os("AXON_BACKEND_DIR").is_none()
            || env::var_os("AXON_UV_PATH").is_none()) {
            return Err(io::Error::new(io::ErrorKind::NotFound, "packaged runtime missing"));
        }
        let mut dev = Command::new(uv_executable()?);
        dev.current_dir(backend_dir()?)
            .args(["run", "--locked", "--no-sync", "python", "-m", "app.sidecar"])
            .env_remove("AXON_DESKTOP_DATA_DIR")
            .env_remove("AXON_BUILD_SHA");
        dev
    };
    command
        .env("SESSION_TOKEN", token)
        .env("PYTHONUTF8", "1")
        .env("PYTHONUNBUFFERED", "1")
        .env("UV_OFFLINE", "true")
        .env("UV_PYTHON_DOWNLOADS", "never")
        // Avoid process-environment imports from an unintended directory.
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    Ok(command)
}
