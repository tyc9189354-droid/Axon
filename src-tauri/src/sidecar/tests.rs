    use super::*;
    use super::runtime::executable_in_path;
    use std::{ffi::OsStr, process::Stdio};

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
