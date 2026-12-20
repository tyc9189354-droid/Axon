"""Dedicated SSH onboarding data and explicit, bounded connectivity checks.

No global SSH configuration, existing keys, authorized_keys, OS services, or
firewall settings are modified. The renderer may obtain public keys only.
The caller must supply a trusted, per-user app data directory outside workspace.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
from uuid import uuid4

from app.tools.code_tools import _drain, _ProcessResult
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

GITHUB_HOST = "github.com"
GITHUB_HOST_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
GITHUB_FINGERPRINT = "SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU"
_REMOTE_OK = "AXON_SSH_OK"
_MAX_FILE = 8192
_MANAGED_CONFIG = "# Axon-managed SSH configuration v1\n"
_MANAGED_HOSTS = "# Axon-managed host keys v1\n"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_USER_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\Z")
_HOST_LABEL_RE = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\Z")
_KEY_RE = re.compile(r"ssh-ed25519 ([A-Za-z0-9+/]+={0,2})(?: [^\r\n\x00-\x1f\x7f]{1,200})?\Z")
_logger = logging.getLogger(__name__)
_NATIVE_OUTPUT_LIMIT = 64 * 1024


class SSHSetupError(ValueError):
    """Sanitized onboarding errors, never including keys, paths or raw output."""


def _platform() -> str:
    return "windows" if os.name == "nt" else "macos" if sys.platform == "darwin" else "linux"


def _trusted_executable(name: str) -> Path | None:
    # No PATH lookup, user projects, relative locations or third-party shims.
    if os.name == "nt":
        root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        if not root.is_absolute():
            return None
        directory = root / "System32"
        candidates = (
            [directory / "WindowsPowerShell" / "v1.0" / "powershell.exe"]
            if name == "powershell" else [directory / "OpenSSH" / (name + ".exe")]
        )
    else:
        candidates = [Path("/usr/bin") / name, Path("/bin") / name]
    for path in candidates:
        try:
            if path.is_file() and os.access(path, os.X_OK):
                return path.resolve(strict=True)
        except OSError:
            continue
    return None


def _host(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 253 or "%" in value:
        raise SSHSetupError("Invalid remote host.")
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if all(_HOST_LABEL_RE.fullmatch(part) for part in value.split(".")):
            return value.lower()
        raise SSHSetupError("Invalid remote host.") from None


def _public_key(value: str) -> tuple[str, str]:
    # A canonical OpenSSH Ed25519 public blob contains exactly two bstrings:
    # the 11-byte algorithm and the 32-byte public key. No authorized_keys
    # options, host aliases, comments containing commands or other algorithms.
    if not isinstance(value, str) or len(value) > 512:
        raise SSHSetupError("An Ed25519 public key is required.")
    match = _KEY_RE.fullmatch(value.strip(" \t\r\n"))
    if not match:
        raise SSHSetupError("An Ed25519 public key is required.")
    try:
        raw = base64.b64decode(match.group(1), validate=True)
    except (ValueError, binascii.Error):
        raise SSHSetupError("An Ed25519 public key is required.") from None
    if len(raw) != 51 or raw[:15] != struct.pack(">I", 11) + b"ssh-ed25519" or raw[15:19] != struct.pack(">I", 32):
        raise SSHSetupError("An Ed25519 public key is required.")
    key = "ssh-ed25519 " + base64.b64encode(raw).decode("ascii")
    fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")
    return key, fingerprint


def _profile(host: str, user: str, port: int, host_key: str, fingerprint: str) -> dict:
    host = _host(host)
    if host in {"github.com", "ssh.github.com"}:
        raise SSHSetupError("Use the separately opt-in GitHub setup for GitHub.")
    if not isinstance(user, str) or not _USER_RE.fullmatch(user):
        raise SSHSetupError("Invalid remote account name.")
    if type(port) is not int or not 1 <= port <= 65535:
        raise SSHSetupError("Invalid SSH port.")
    key, expected = _public_key(host_key)
    if not isinstance(fingerprint, str) or fingerprint != expected:
        raise SSHSetupError("Host key fingerprint does not match the supplied verified fingerprint.")
    return {"host": host, "user": user, "port": port, "host_key": key, "fingerprint": expected}


def _safe_stat(path: Path, directory: bool = False) -> os.stat_result | None:
    try:
        result = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise SSHSetupError("SSH onboarding storage is inaccessible.") from None
    if (
        stat.S_ISLNK(result.st_mode)
        or getattr(result, "st_file_attributes", 0) & _REPARSE
        or (not stat.S_ISDIR(result.st_mode) if directory else
            not stat.S_ISREG(result.st_mode) or result.st_nlink != 1)
    ):
        raise SSHSetupError("SSH onboarding storage contains an unsafe file or link.")
    return result


def _verify_posix(info: os.stat_result, private: bool) -> None:
    if os.name != "nt":
        if info.st_uid != os.getuid() or (private and info.st_mode & 0o077):
            raise SSHSetupError("SSH onboarding storage must be owned and accessible only by this user.")


def _read(path: Path, *, private: bool = True) -> str | None:
    st = _safe_stat(path)
    if st is None:
        return None
    _verify_posix(st, private)
    if st.st_size > _MAX_FILE:
        raise SSHSetupError("SSH onboarding storage exceeds the size limit.")
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
                raise SSHSetupError("SSH onboarding storage changed during verification.")
            data = stream.read(_MAX_FILE + 1)
        if len(data) > _MAX_FILE:
            raise SSHSetupError("SSH onboarding storage exceeds the size limit.")
        return data.decode("utf-8")
    except (OSError, UnicodeError):
        raise SSHSetupError("SSH onboarding storage could not be read.") from None


def _write_new(path: Path, content: str) -> None:
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags, 0o600), "wb") as stream:
            stream.write(content.encode("utf-8"))
    except OSError:
        raise SSHSetupError("SSH onboarding storage could not be created.") from None


def _write_replace(root: Path, name: str, content: str) -> None:
    destination = root / name
    previous = _safe_stat(destination)
    if previous is not None:
        _verify_posix(previous, True)
    temporary = root / ("state-" + uuid4().hex)
    _write_new(temporary, content)
    try:
        _safe_stat(destination)
        temporary.replace(destination)
    except OSError:
        raise SSHSetupError("SSH onboarding settings could not be saved.") from None
    finally:
        temporary.unlink(missing_ok=True)


async def _server_status() -> str:
    # Read only a passive SSH identification line from loopback: no login,
    # credentials, interface scanning, server enablement or firewall mutation.
    writer = None
    try:
        async with asyncio.timeout(0.6):
            reader, writer = await asyncio.open_connection("127.0.0.1", 22, limit=512)
            line = await reader.readline()
        return "ssh_listening" if (line.startswith((b"SSH-2.0-", b"SSH-1.99-")) and len(line) <= 255) else "unknown"
    except (TimeoutError, ConnectionRefusedError):
        return "not_detected"
    except (OSError, ValueError):
        return "unknown"
    finally:
        if writer is not None:
            writer.close()


class SSHSetup:
    """Per-desktop session service; all mutable operations are serialized."""

    def __init__(self, root: Path):
        root = Path(root)
        if not root.is_absolute():
            raise SSHSetupError("SSH onboarding requires an absolute app data directory.")
        self.root = root
        self._lock = asyncio.Lock()

    @property
    def client_available(self) -> bool:
        return _trusted_executable("ssh") is not None and _trusted_executable("ssh-keygen") is not None

    async def _command(self, name: str, args: list[str], *, timeout: float = 15):
        executable = _trusted_executable(name)
        if executable is None:
            raise SSHSetupError("System OpenSSH or required OS security utility is unavailable.")
        # Native system binaries require normal OS identity/profile information,
        # especially on Windows. Never expose API credentials, agent sockets,
        # proxies, PS profile/module paths, or application PATH entries.
        environment = {}
        if os.name == "nt":
            keys = ("SystemRoot", "WINDIR", "TEMP", "TMP", "USERPROFILE", "USERNAME",
                    "USERDOMAIN", "HOMEDRIVE", "HOMEPATH", "ProgramData",
                    "LOCALAPPDATA", "APPDATA", "COMPUTERNAME")
            environment.update({key: os.environ[key] for key in keys if key in os.environ})
            system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
            powershell = system32 / "WindowsPowerShell" / "v1.0"
            environment["PATH"] = os.pathsep.join(map(str, (system32, system32 / "OpenSSH", powershell)))
            environment["PSModulePath"] = str(powershell / "Modules")
        else:
            environment.update({"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
            if "HOME" in os.environ:
                environment["HOME"] = os.environ["HOME"]
        try:
            # These fixed utilities never execute local user commands: SSH uses
            # isolated configs, no proxy/agents/forwarding, and no shell;
            # PowerShell receives only a fixed noninteractive ACL script.
            process = subprocess.Popen(
                [str(executable), *args], cwd=self.root, env=environment, shell=False,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
                   else {"start_new_session": True}),
            )
        except OSError as error:
            _logger.warning("SSH native utility launch failed (%s; errno=%s).", name, error.errno)
            raise SSHSetupError(f"SSH onboarding could not start the system {name} utility.") from None
        tasks = [asyncio.create_task(asyncio.to_thread(_drain, process.stdout, _NATIVE_OUTPUT_LIMIT)),
                 asyncio.create_task(asyncio.to_thread(_drain, process.stderr, _NATIVE_OUTPUT_LIMIT)),
                 asyncio.create_task(asyncio.to_thread(process.wait))]
        joined = asyncio.gather(*tasks)
        try:
            stdout, stderr, returncode = await asyncio.wait_for(asyncio.shield(joined), timeout)
            return _ProcessResult(returncode, stdout.decode("utf-8", errors="replace"),
                                  stderr.decode("utf-8", errors="replace"))
        except asyncio.TimeoutError:
            _logger.warning("SSH native utility timed out (%s).", name)
            raise SSHSetupError(f"SSH onboarding system {name} operation timed out.") from None
        except (OSError, RuntimeError) as error:
            _logger.warning("SSH native utility operation failed (%s; %s).", name, type(error).__name__)
            raise SSHSetupError(f"SSH onboarding system {name} operation failed.") from None
        finally:
            if process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _windows_acl(self, paths: list[Path], *, initialize_directory: bool = False, initialize_files: bool = False) -> None:
        if os.name != "nt" or not paths:
            return
        # Paths encoded as data, never PowerShell syntax, no arbitrary script.
        # Fresh directory ACL is protected and inherited only by current SID.
        # Reuse validates every existing key/config/profile instead of weakening
        # an unknown ACL. The protected directory also keeps public metadata private.
        encoded_paths = ",".join("'" + base64.b64encode(str(path).encode("utf-8")).decode("ascii") + "'" for path in paths)
        script = f"""
$ErrorActionPreference='Stop'
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
foreach($b in @({encoded_paths})) {{
 $p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b))
 $acl=Get-Acl -LiteralPath $p
"""
        if initialize_directory or initialize_files:
            inheritance = ("([Security.AccessControl.InheritanceFlags]::ContainerInherit -bor "
                           "[Security.AccessControl.InheritanceFlags]::ObjectInherit)"
                           if initialize_directory else "[Security.AccessControl.InheritanceFlags]::None")
            script += f"""
 $acl.SetOwner($sid)
 $acl.SetAccessRuleProtection($true,$false)
 foreach($r in @($acl.GetAccessRules($true,$false,[Security.Principal.SecurityIdentifier]))) {{
  $acl.RemoveAccessRuleAll($r)
 }}
 $rule=[Security.AccessControl.FileSystemAccessRule]::new($sid,[Security.AccessControl.FileSystemRights]::FullControl,{inheritance},[Security.AccessControl.PropagationFlags]::None,[Security.AccessControl.AccessControlType]::Allow)
 $acl.AddAccessRule($rule)
 Set-Acl -LiteralPath $p -AclObject $acl
 $acl=Get-Acl -LiteralPath $p
 if(-not $acl.AreAccessRulesProtected) {{ throw 'inheritance' }}
"""
        script += """
 if($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $sid.Value) { throw 'owner' }
 $rules=@($acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
 if($rules.Count -eq 0) { throw 'empty' }
 foreach($r in $rules) { if($r.IdentityReference.Value -ne $sid.Value -or $r.AccessControlType -ne 'Allow') { throw 'unsafe' } }
}
"""
        result = await self._command("powershell", ["-NoProfile", "-NonInteractive", "-EncodedCommand",
                                      base64.b64encode(script.encode("utf-16-le")).decode("ascii")], timeout=45)
        if result.returncode:
            # Do not print raw PowerShell output, which may contain local paths.
            _logger.warning("SSH Windows ACL verification failed (exit=%s).", result.returncode)
            raise SSHSetupError(f"SSH onboarding requires a private current-user Windows ACL (exit {result.returncode}).")

    async def _root(self, *, create: bool = False) -> bool:
        # Reject redirected final storage and parents. On macOS the conventional
        # /var alias is resolved by the trusted caller, as in pytest temp dirs.
        for ancestor in reversed(self.root.parents):
            _safe_stat(ancestor, directory=True)
        st = _safe_stat(self.root, directory=True)
        if st is None:
            if not create:
                return False
            try:
                self.root.parent.mkdir(parents=True, exist_ok=True)
                self.root.mkdir(mode=0o700)
            except OSError:
                raise SSHSetupError("SSH onboarding storage could not be created.") from None
            await self._windows_acl([self.root], initialize_directory=True)
            st = _safe_stat(self.root, directory=True)
        if st is None:
            raise SSHSetupError("SSH onboarding storage is unavailable.")
        _verify_posix(st, True)
        await self._windows_acl([self.root])
        return True

    def _pair_paths(self, name: str) -> tuple[Path, Path, Path]:
        directory = self.root / name
        return directory, directory / "id_ed25519", directory / "id_ed25519.pub"

    async def _identity(self, name: str) -> str | None:
        directory, private, public = self._pair_paths(name)
        entry = _safe_stat(directory, directory=True)
        if entry is None:
            return None
        _verify_posix(entry, True)
        private_st, public_st = _safe_stat(private), _safe_stat(public)
        if private_st is None or public_st is None:
            raise SSHSetupError("An incomplete existing SSH identity was preserved; repair it before retrying.")
        _verify_posix(private_st, True)
        _verify_posix(public_st, False)
        await self._windows_acl([directory, private, public])
        value = _read(public, private=False)
        if value is None:
            raise SSHSetupError("An existing SSH public key is unavailable.")
        return _public_key(value)[0]

    async def _create_identity(self, name: str) -> None:
        if not self.client_available:
            raise SSHSetupError("System OpenSSH Client is unavailable. Install it through the OS and retry.")
        if await self._identity(name) is not None:
            return
        directory, private, public = self._pair_paths(name)
        try:
            directory.mkdir(mode=0o700)
        except OSError:
            raise SSHSetupError("SSH identity storage could not be created.") from None
        await self._windows_acl([directory], initialize_directory=True)
        if _safe_stat(private) is not None or _safe_stat(public) is not None:
            raise SSHSetupError("An existing SSH key was preserved.")
        # cryptography creates the same standard OpenSSH key format on every OS,
        # without Win32 ssh-keygen's console/passphrase argument quirks. Its
        # private serialization is never written to stdout or passed to a process.
        try:
            generated = ed25519.Ed25519PrivateKey.generate()
            private_text = generated.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                serialization.NoEncryption(),
            ).decode("ascii")
            public_text = generated.public_key().public_bytes(
                serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH,
            ).decode("ascii") + " Axon-" + name + "\n"
            _write_new(private, private_text)
            _write_new(public, public_text)
        except (ValueError, TypeError, OSError):
            raise SSHSetupError("SSH key creation failed; existing files were preserved.") from None
        await self._windows_acl([private, public], initialize_files=True)
        if await self._identity(name) is None:
            raise SSHSetupError("SSH key creation failed; existing files were preserved.")

    async def _load_profile(self) -> dict | None:
        path = self.root / "remote-profile.json"
        if _safe_stat(path) is None:
            return None
        await self._windows_acl([path])
        raw = _read(path)
        try:
            value = json.loads(raw)
            if not isinstance(value, dict) or set(value) != {"host", "user", "port", "host_key", "fingerprint"}:
                raise ValueError
            return _profile(**value)
        except (ValueError, TypeError):
            raise SSHSetupError("An existing remote SSH profile is invalid; it was preserved.") from None

    def _managed_render(self, profile: dict | None, github: bool) -> tuple[str, Path, str] | None:
        if profile is None and not github:
            return None
        # OpenSSH expands %, environment variables and tilde in these fields.
        # Reject ambiguous path characters instead of attempting shell quoting.
        # Spaces and ordinary Unicode are safe in a quoted absolute config path.
        root = self.root.as_posix()
        if any(char in root for char in ('"', '\\', '%', '$', '~')) or any(ord(char) < 32 for char in root):
            return None
        lines = []
        aliases = []
        if github:
            lines.append("axon-github " + GITHUB_HOST_KEY)
            aliases.extend(["Host axon-github", "    HostName github.com", "    HostKeyAlias axon-github", "    User git", "    Port 22",
                            f'    IdentityFile "{root}/github/id_ed25519"'])
        if profile is not None:
            host, port = profile["host"], profile["port"]
            # HostKeyAlias is a literal trust label independent of host and port.
            # Each exported identity must trust only its own pinned host key.
            lines.append("axon-remote " + profile["host_key"])
            aliases.extend(["Host axon-remote", "    HostName " + host, "    HostKeyAlias axon-remote", "    User " + profile["user"],
                            "    Port " + str(port), f'    IdentityFile "{root}/remote/id_ed25519"'])
        hosts_content = _MANAGED_HOSTS + "\n".join(lines) + "\n"
        # Immutable, content-addressed trust file means replacing the config is
        # atomic: old config and new config both keep their own correct pins.
        trust_file = self.root / ("axon_known_" + hashlib.sha256(hosts_content.encode("utf-8")).hexdigest())
        config = _MANAGED_CONFIG + "\n".join(aliases) + "\n" + "\n".join([
            "Host *", f'    UserKnownHostsFile "{trust_file.as_posix()}"',
            "    GlobalKnownHostsFile none", "    StrictHostKeyChecking yes",
            "    HostKeyAlgorithms ssh-ed25519", "    UpdateHostKeys no",
            "    VerifyHostKeyDNS no", "    CheckHostIP no", "    IdentityAgent none",
            "    IdentitiesOnly yes", "    BatchMode yes", "    PasswordAuthentication no",
            "    KbdInteractiveAuthentication no", "    PreferredAuthentications publickey",
            "    ProxyCommand none", "    ControlMaster no", "    PermitLocalCommand no",
            "    ClearAllForwardings yes", "    ForwardAgent no", "    ConnectTimeout 8",
            "    ConnectionAttempts 1", "Host * !axon-github !axon-remote", "    IdentityFile none",
            "",
        ])
        return config, trust_file, hosts_content

    async def _sync_config(self, profile: dict | None, github: bool) -> None:
        rendered = self._managed_render(profile, github)
        if rendered is None:
            return
        config, trust_file, hosts = rendered
        config_file = self.root / "axon_ssh_config"
        existing = [path for path in (config_file, trust_file) if _safe_stat(path) is not None]
        await self._windows_acl(existing)
        old_config = _read(config_file)
        if old_config is not None and not old_config.startswith(_MANAGED_CONFIG):
            raise SSHSetupError("An existing SSH configuration was preserved; Axon only updates its own managed configuration.")
        old_hosts = _read(trust_file)
        if old_hosts is None:
            _write_new(trust_file, hosts)
            await self._windows_acl([trust_file], initialize_files=True)
        elif old_hosts != hosts:
            raise SSHSetupError("An unexpected existing host key file was preserved.")
        if old_config != config:
            _write_replace(self.root, config_file.name, config)
            await self._windows_acl([config_file], initialize_files=True)

    async def _config_path(self, profile: dict | None, github: bool) -> str | None:
        rendered = self._managed_render(profile, github)
        if rendered is None:
            return None
        config, trust_file, hosts = rendered
        config_file = self.root / "axon_ssh_config"
        if _safe_stat(config_file) is None or _safe_stat(trust_file) is None:
            return None
        await self._windows_acl([config_file, trust_file])
        # Incomplete or externally changed configs are never presented as usable.
        if _read(config_file) != config or _read(trust_file) != hosts:
            return None
        return str(config_file)

    async def _status(self) -> dict:
        exists = await self._root()
        remote = github = profile = None
        completed = False
        config_path = None
        if exists:
            remote = await self._identity("remote")
            github = await self._identity("github")
            profile = await self._load_profile()
            config_path = await self._config_path(profile, github is not None)
            marker = self.root / "completed"
            if _safe_stat(marker) is not None:
                await self._windows_acl([marker])
                if _read(marker) != "completed\n":
                    raise SSHSetupError("An existing SSH onboarding marker is invalid.")
                completed = True
        return {
            "platform": _platform(), "initialized": remote is not None,
            "completed": completed, "client_available": self.client_available,
            "remote_public_key": remote, "github_public_key": github,
            "remote_profile": None if profile is None else {k: profile[k] for k in ("host", "user", "port", "fingerprint")},
            "server_status": await _server_status(), "config_path": config_path,
        }

    async def status(self) -> dict:
        async with self._lock:
            return await self._status()

    async def initialize(self) -> dict:
        async with self._lock:
            await self._root(create=True)
            await self._create_identity("remote")
            return await self._status()

    async def enable_github(self) -> dict:
        async with self._lock:
            await self._root(create=True)
            await self._create_identity("github")
            await self._sync_config(await self._load_profile(), True)
            return await self._status()

    async def save_remote(self, host: str, user: str, port: int, host_key: str, fingerprint: str) -> dict:
        profile = _profile(host, user, port, host_key, fingerprint)
        async with self._lock:
            await self._root(create=True)
            if await self._identity("remote") is None:
                raise SSHSetupError("Initialize the remote SSH identity first.")
            existing = self.root / "remote-profile.json"
            if _safe_stat(existing) is not None:
                await self._windows_acl([existing])
            _write_replace(self.root, existing.name, json.dumps(profile, separators=(",", ":")) + "\n")
            await self._windows_acl([existing], initialize_files=True)
            await self._sync_config(profile, await self._identity("github") is not None)
            return await self._status()

    async def finish(self) -> dict:
        async with self._lock:
            await self._root(create=True)
            marker = self.root / "completed"
            if _safe_stat(marker) is None:
                _write_new(marker, "completed\n")
                await self._windows_acl([marker], initialize_files=True)
            return await self._status()

    async def _test(self, identity: str, host: str, user: str, port: int, host_key: str) -> dict:
        if await self._identity(identity) is None:
            raise SSHSetupError("The selected SSH identity must be created first.")
        # Isolated, fresh files mean we never read ~/.ssh/config, global known
        # hosts, agents, proxy scripts, or persisted stale trust entries.
        unique = uuid4().hex
        config = self.root / ("config-" + unique)
        known_hosts = self.root / ("known-" + unique)
        label = host if port == 22 else f"[{host}]:{port}"
        _write_new(config, "# Axon isolated SSH configuration\n")
        try:
            _write_new(known_hosts, f"{label} {host_key}\n")
            await self._windows_acl([config, known_hosts], initialize_files=True)
            args = ["-F", config.name, "-T", "-p", str(port), "-l", user,
                    "-i", identity + "/id_ed25519"]
            options = {
                "UserKnownHostsFile": known_hosts.name, "GlobalKnownHostsFile": "none",
                "StrictHostKeyChecking": "yes", "HostKeyAlgorithms": "ssh-ed25519",
                "UpdateHostKeys": "no", "VerifyHostKeyDNS": "no",
                "IdentityAgent": "none", "IdentitiesOnly": "yes",
                "BatchMode": "yes", "PasswordAuthentication": "no",
                "KbdInteractiveAuthentication": "no", "PreferredAuthentications": "publickey",
                "ProxyCommand": "none", "ControlMaster": "no", "PermitLocalCommand": "no",
                "ClearAllForwardings": "yes", "ForwardAgent": "no", "ConnectTimeout": "8",
                "ConnectionAttempts": "1", "RequestTTY": "no",
            }
            for key, value in options.items():
                args += ["-o", f"{key}={value}"]
            args += ["--", host]
            if identity == "remote":
                args += ["echo " + _REMOTE_OK]
            result = await self._command("ssh", args)
            if identity == "github":
                ok = result.returncode == 1 and re.search(
                    r"(?m)^Hi [A-Za-z0-9_.-]+! You've successfully authenticated, but GitHub does not provide shell access\.\s*$",
                    result.stdout + "\n" + result.stderr) is not None
            else:
                ok = result.returncode == 0 and any(line.strip() == _REMOTE_OK for line in result.stdout.splitlines())
            return {"ok": ok, "message": "SSH authentication verified." if ok else
                    "SSH authentication failed. Verify the public key, host fingerprint, account, port and network."}
        finally:
            config.unlink(missing_ok=True)
            known_hosts.unlink(missing_ok=True)

    async def test_github(self) -> dict:
        async with self._lock:
            if not await self._root():
                raise SSHSetupError("Opt in to GitHub SSH before testing.")
            if _public_key(GITHUB_HOST_KEY)[1] != GITHUB_FINGERPRINT:
                raise SSHSetupError("The GitHub host pin failed integrity verification.")
            return await self._test("github", GITHUB_HOST, "git", 22, GITHUB_HOST_KEY)

    async def test_remote(self) -> dict:
        async with self._lock:
            if not await self._root():
                raise SSHSetupError("Configure a verified remote SSH profile before testing.")
            profile = await self._load_profile()
            if profile is None:
                raise SSHSetupError("Configure a verified remote SSH profile before testing.")
            return await self._test("remote", profile["host"], profile["user"], profile["port"], profile["host_key"])
