//! Native supervisor for the trusted, prepared Python backend.
//! No shell, executable path or arguments from the renderer are accepted.
use command_group::{CommandGroup, GroupChild};
use serde::{Deserialize, Serialize};
use std::{
    env,
    ffi::OsStr,
    io::{self, BufRead, BufReader, Read, Write},
    net::{Ipv4Addr, SocketAddr, TcpStream},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc, Mutex,
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

const START_TIMEOUT: Duration = Duration::from_secs(25);
const STOP_TIMEOUT: Duration = Duration::from_secs(12);
const STARTING: &str = "Backend starting.";
const FAILED: &str = "Backend failed to start. Repair or reinstall Axon; developers can verify the prepared backend.";
const STOPPED: &str = "Backend is stopped.";

// Never derive Debug: connection data contains a sensitive session credential.
#[derive(Clone, Serialize)]
pub struct Connection {
    base_url: String,
    session_token: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ready {
    port: u16,
}

fn session_token() -> Result<String, &'static str> {
    let mut random = [0_u8; 32];
    getrandom::getrandom(&mut random).map_err(|_| FAILED)?;
    let mut token = String::with_capacity(64);
    for byte in random {
        use std::fmt::Write;
        write!(&mut token, "{byte:02x}").map_err(|_| FAILED)?;
    }
    Ok(token)
}

fn trusted_path(name: &str, fallback: impl FnOnce() -> PathBuf) -> io::Result<PathBuf> {
    let selected = env::var_os(name).map(PathBuf::from).unwrap_or_else(fallback);
    if !selected.is_absolute() {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "absolute path required"));
    }
    selected.canonicalize()
}

fn executable_in_path(name: &OsStr) -> Option<PathBuf> {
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
        .env("AXON_DESKTOP_DATA_DIR", data);
    Ok(command)
}

fn make_command(token: &str, resources: &Path, data: &Path) -> io::Result<Command> {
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
            .env_remove("AXON_DESKTOP_DATA_DIR");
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

fn spawn_group(command: &mut Command) -> io::Result<GroupChild> {
    #[cfg(windows)]
    {
        // CREATE_NO_WINDOW (0x08000000); the crate also adds
        // CREATE_SUSPENDED and assigns the Job Object before resuming.
        command
            .group()
            .creation_flags(0x08000000)
            .kill_on_drop(true)
            .spawn()
    }
    #[cfg(unix)]
    {
        command.group_spawn()
    }
}

fn parse_port(reader: &mut impl BufRead) -> Result<u16, &'static str> {
    // Bound the unauthenticated stdout protocol. The only acceptable message
    // is one JSON line from the trusted launcher, never a URL or executable.
    let mut line = Vec::new();
    reader.take(129).read_until(b'\n', &mut line).map_err(|_| FAILED)?;
    if line.len() > 128 || line.last() != Some(&b'\n') {
        return Err(FAILED);
    }
    let ready: Ready = serde_json::from_slice(&line).map_err(|_| FAILED)?;
    if ready.port == 0 {
        return Err(FAILED);
    }
    Ok(ready.port)
}

fn authenticated_ready(port: u16, token: &str) -> bool {
    let address = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(500)) else {
        return false;
    };
    if stream.set_read_timeout(Some(Duration::from_millis(500))).is_err()
        || stream.set_write_timeout(Some(Duration::from_millis(500))).is_err()
    {
        return false;
    }
    // Do not use ambient proxy settings, DNS, redirect handling, browser
    // credentials, or a public /health endpoint as the trust handshake.
    if write!(
        stream,
        "GET /api/skills HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\nConnection: close\r\n\r\n"
    ).is_err() {
        return false;
    }
    let mut line = Vec::new();
    if BufReader::new(stream).take(128).read_until(b'\n', &mut line).is_err() {
        return false;
    }
    line.starts_with(b"HTTP/1.1 200 ") || line.starts_with(b"HTTP/1.0 200 ")
}

struct Sidecar {
    child: GroupChild,
    reader: Option<JoinHandle<()>>,
    connection: Option<Connection>,
    stopped: bool,
}

impl Sidecar {
    fn spawn(mut command: Command) -> Result<(Self, mpsc::Receiver<Result<u16, &'static str>>), &'static str> {
        let child = spawn_group(&mut command).map_err(|_| FAILED)?;
        let mut owned = Self { child, reader: None, connection: None, stopped: false };
        let output = owned.child.inner().stdout.take().ok_or(FAILED)?;
        let (tx, rx) = mpsc::channel();
        owned.reader = Some(thread::spawn(move || {
            let mut reader = BufReader::new(output);
            let ready = parse_port(&mut reader);
            let _ = tx.send(ready);
            // Drain any subsequent output without storing, printing, or
            // interpreting it. Child stderr is discarded as well.
            let _ = io::copy(&mut reader, &mut io::sink());
        }));
        Ok((owned, rx))
    }

    fn start(stopping: &AtomicBool, resources: &Path, data: &Path) -> Result<Self, &'static str> {
        let token = session_token()?;
        let (mut owned, rx) = Self::spawn(make_command(&token, resources, data).map_err(|_| FAILED)?)?;
        let deadline = Instant::now() + START_TIMEOUT;
        let port = loop {
            if stopping.load(Ordering::Acquire) || Instant::now() >= deadline {
                return Err(FAILED);
            }
            match rx.recv_timeout(Duration::from_millis(100)) {
                Ok(value) => break value?,
                Err(mpsc::RecvTimeoutError::Timeout) => {}
                Err(mpsc::RecvTimeoutError::Disconnected) => return Err(FAILED),
            }
        };
        while !stopping.load(Ordering::Acquire) && Instant::now() < deadline {
            if authenticated_ready(port, &token) {
                // Ensure the owned group still has a running backend.
                if owned.child.try_wait().map_err(|_| FAILED)?.is_some() {
                    break;
                }
                owned.connection = Some(Connection {
                    base_url: format!("http://127.0.0.1:{port}"),
                    session_token: token,
                });
                return Ok(owned);
            }
            thread::sleep(Duration::from_millis(100));
        }
        Err(FAILED)
    }

    fn stop(&mut self, grace: Duration) {
        if self.stopped {
            return;
        }
        self.stopped = true;
        // Close the parent's stdin writer: Python's watcher requests uvicorn
        // graceful shutdown, cancelling graph jobs and their subprocesses.
        drop(self.child.inner().stdin.take());
        let until = Instant::now() + grace;
        // Wait for the stdout pipe to reach EOF (server and inherited handles
        // gone) rather than blocking indefinitely in a group wait.
        let mut done = false;
        while Instant::now() < until {
            if self.reader.as_ref().is_some_and(|reader| reader.is_finished()) {
                if self.child.try_wait().is_ok_and(|result| result.is_some()) {
                    done = true;
                    break;
                }
            }
            thread::sleep(Duration::from_millis(40));
        }
        if !done {
            // Force-kill the whole owned job/process group, not just uv.
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
        // In the supported trusted-child case the output pipe now closed.
        // Do not block shutdown on a deliberately escaped process retaining
        // an inherited handle outside the group's control.
        if self.reader.as_ref().is_some_and(|reader| reader.is_finished()) {
            if let Some(reader) = self.reader.take() {
                let _ = reader.join();
            }
        }
        self.connection = None;
    }
}

impl Drop for Sidecar {
    fn drop(&mut self) {
        // Early startup failures and panic paths must reap the owned tree.
        self.stop(STOP_TIMEOUT);
    }
}

enum Status {
    Starting,
    Running(Sidecar),
    Failed,
    Stopped,
}

struct Shared {
    status: Mutex<Status>,
    stopping: AtomicBool,
}

/// Only the native setup hook can start the sidecar. The renderer can retrieve
/// its ready connection but cannot run commands or start arbitrary processes.
pub struct Backend {
    shared: Arc<Shared>,
    starter: Mutex<Option<JoinHandle<()>>>,
}

impl Backend {
    pub fn launch(resources: PathBuf, data: PathBuf) -> Self {
        let shared = Arc::new(Shared { status: Mutex::new(Status::Starting), stopping: AtomicBool::new(false) });
        let worker_shared = Arc::clone(&shared);
        let worker = thread::spawn(move || {
            let result = Sidecar::start(&worker_shared.stopping, &resources, &data);
            if let Ok(mut status) = worker_shared.status.lock() {
                // Stop may have run while startup was in progress.
                *status = if worker_shared.stopping.load(Ordering::Acquire) {
                    drop(result);
                    Status::Stopped
                } else {
                    match result {
                        Ok(sidecar) => Status::Running(sidecar),
                        Err(_) => Status::Failed,
                    }
                };
            }
        });
        Self { shared, starter: Mutex::new(Some(worker)) }
    }

    pub fn connection(&self) -> Result<Connection, &'static str> {
        let mut status = self.shared.status.lock().map_err(|_| FAILED)?;
        match &mut *status {
            Status::Starting => Err(STARTING),
            Status::Failed => Err(FAILED),
            Status::Stopped => Err(STOPPED),
            Status::Running(child) => {
                // A crashed child must never yield a stale credential.
                match child.child.try_wait() {
                    Ok(None) => child.connection.clone().ok_or(FAILED),
                    _ => {
                        *status = Status::Failed;
                        Err(FAILED)
                    }
                }
            }
        }
    }

    pub fn stop(&self) {
        self.shared.stopping.store(true, Ordering::Release);
        if let Ok(mut holder) = self.starter.lock() {
            if let Some(worker) = holder.take() {
                let _ = worker.join();
            }
        }
        if let Ok(mut status) = self.shared.status.lock() {
            let previous = std::mem::replace(&mut *status, Status::Stopped);
            drop(status);
            drop(previous);
        }
    }
}

impl Drop for Backend {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn python() -> PathBuf {
        executable_in_path(OsStr::new(if cfg!(windows) { "python.exe" } else { "python3" }))
            .expect("CI must install Python for native lifecycle tests")
    }

    fn script(code: &str, token: &str) -> Command {
        let mut command = Command::new(python());
        command
            .args(["-u", "-c", code])
            .env("SESSION_TOKEN", token)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        command
    }

    #[test]
    fn parses_only_a_bounded_loopback_port_message_and_token_is_random() {
        let mut message = &b"{\"port\":12345}\n"[..];
        assert_eq!(parse_port(&mut message), Ok(12345));
        for raw in [
            &b"{\"port\":0}\n"[..],
            &b"{\"port\":65536}\n"[..],
            &b"{\"port\":1234,\"url\":\"http://example.org\"}\n"[..],
            &b"{\"port\":12345}"[..],
            &b"http://localhost:12345\n"[..],
        ] {
            assert!(parse_port(&mut &raw[..]).is_err());
        }
        assert!(parse_port(&mut &vec![b'a'; 130][..]).is_err());
        let a = session_token().unwrap();
        let b = session_token().unwrap();
        assert_eq!(a.len(), 64);
        assert!(a.bytes().all(|byte| byte.is_ascii_hexdigit()));
        assert_ne!(a, b);
    }

    #[test]
    fn native_authenticated_readiness_and_graceful_stdin_stop() {
        const SERVER: &str = r#"
import os, json, sys, threading, socketserver
from http.server import HTTPServer, BaseHTTPRequestHandler
# HTTPServer.server_bind() resolves the hostname via socket.getfqdn(),
# which can exceed the startup deadline on offline/native CI. Like the
# actual sidecar, this fixture uses numeric loopback exclusively.
class LoopbackServer(HTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        valid=self.path == '/api/skills' and self.headers.get('Authorization') == 'Bearer '+os.environ['SESSION_TOKEN']
        self.send_response(200 if valid else 401)
        self.end_headers()
    def log_message(self, *args): pass
server=LoopbackServer(('127.0.0.1',0), Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
print(json.dumps({'port':server.server_port}), flush=True)
sys.stdin.buffer.read()
server.shutdown()
server.server_close()
"#;
        let token = session_token().unwrap();
        let (mut sidecar, rx) = Sidecar::spawn(script(SERVER, &token)).unwrap();
        let port = rx.recv_timeout(Duration::from_secs(10)).unwrap().unwrap();
        assert!(!authenticated_ready(port, "wrong"));
        assert!(authenticated_ready(port, &token));
        sidecar.stop(Duration::from_secs(5));
        assert!(!authenticated_ready(port, &token));
        assert!(sidecar.child.try_wait().unwrap().unwrap().success(), "server did not stop gracefully");
    }

    #[test]
    fn forced_stop_reaps_native_child_and_descendant() {
        // A grandchild opens a real loopback listener and inherits stdout;
        // both parent and grandchild ignore stdin EOF so force-stop is needed.
        const TREE: &str = r#"
import subprocess, sys, time
child=r'''
import json,socket,time
with socket.socket() as s:
    s.bind(("127.0.0.1",0))
    s.listen()
    print(json.dumps({"port":s.getsockname()[1]}), flush=True)
    time.sleep(60)
'''
subprocess.Popen([sys.executable,'-u','-c',child],stdin=subprocess.DEVNULL)
time.sleep(60)
"#;
        let (mut sidecar, rx) = Sidecar::spawn(script(TREE, "test")).unwrap();
        let port = rx.recv_timeout(Duration::from_secs(10)).unwrap().unwrap();
        let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
        assert!(TcpStream::connect_timeout(&addr, Duration::from_secs(1)).is_ok());
        sidecar.stop(Duration::from_millis(150));
        let until = Instant::now() + Duration::from_secs(5);
        while Instant::now() < until && TcpStream::connect_timeout(&addr, Duration::from_millis(200)).is_ok() {
            thread::sleep(Duration::from_millis(50));
        }
        assert!(TcpStream::connect_timeout(&addr, Duration::from_millis(200)).is_err(), "descendant listener survived");
        assert!(sidecar.child.try_wait().unwrap().is_some());
    }
}
