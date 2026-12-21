//! Native supervisor for the trusted, prepared Python backend.
//! No shell, executable path or arguments from the renderer are accepted.
mod runtime;
use runtime::make_command;

use command_group::{CommandGroup, GroupChild};
use serde::{Deserialize, Serialize};
use std::{
    io::{self, BufRead, BufReader, Read, Write},
    net::{Ipv4Addr, SocketAddr, TcpStream},
    path::{Path, PathBuf},
    process::Command,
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
mod tests;
