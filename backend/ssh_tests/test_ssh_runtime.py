from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
import os
import stat

import pytest

from app.ssh import SSHSetup, SSHSetupError
from app.ssh.setup import (
    GITHUB_FINGERPRINT,
    GITHUB_HOST_KEY,
    _host,
    _profile,
    _public_key,
)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    async def no_server_probe():
        return "not_detected"
    monkeypatch.setattr("app.ssh.setup._server_status", no_server_probe)
    return SSHSetup(tmp_path.resolve() / "Axon data" / "ssh")


@pytest.mark.asyncio
async def test_openssh_keys_separate_opt_in_and_idempotent_restart(setup):
    assert setup.client_available, "Native OS OpenSSH Client is needed for this SSH verification gate"
    before = await setup.status()
    assert before["initialized"] is False and before["github_public_key"] is None
    assert not setup.root.exists()
    initial = await setup.initialize()
    assert initial["initialized"] and initial["remote_public_key"].startswith("ssh-ed25519 ")
    assert initial["github_public_key"] is None
    remote = setup.root / "remote" / "id_ed25519"
    before_bytes = remote.read_bytes()
    assert b"PRIVATE KEY" in before_bytes
    # Native OpenSSH must accept the generated key in its standard format.
    fingerprint = await setup._command("ssh-keygen", ["-lf", str(remote) + ".pub"])
    assert fingerprint.returncode == 0
    assert _public_key(initial["remote_public_key"])[1] in fingerprint.stdout
    derived = await setup._command("ssh-keygen", ["-y", "-f", str(remote)])
    assert derived.returncode == 0
    assert _public_key(derived.stdout)[0] == initial["remote_public_key"]
    assert "PRIVATE KEY" not in str(initial)
    assert not (setup.root / "github").exists()
    if os.name != "nt":
        assert stat.S_IMODE(setup.root.stat().st_mode) == 0o700
        assert stat.S_IMODE(remote.stat().st_mode) == 0o600
    after = await setup.enable_github()
    assert after["github_public_key"].startswith("ssh-ed25519 ")
    assert after["github_public_key"] != initial["remote_public_key"]
    assert (await setup.enable_github())["github_public_key"] == after["github_public_key"]
    assert (await setup.initialize())["remote_public_key"] == initial["remote_public_key"]
    assert remote.read_bytes() == before_bytes
    assert (await setup.finish())["completed"]
    reloaded = SSHSetup(setup.root)
    assert (await reloaded.status())["completed"]
    assert (await reloaded.status())["github_public_key"] == after["github_public_key"]


@pytest.mark.asyncio
async def test_skip_does_not_create_keys(setup):
    result = await setup.finish()
    assert result["completed"] and not result["initialized"]
    assert result["github_public_key"] is None
    assert not (setup.root / "remote").exists()


@pytest.mark.asyncio
async def test_partial_pair_never_overwritten(setup):
    await setup.initialize()
    path = setup.root / "remote" / "id_ed25519"
    private = path.read_bytes()
    (setup.root / "remote" / "id_ed25519.pub").unlink()
    with pytest.raises(SSHSetupError, match="incomplete"):
        await setup.initialize()
    assert path.read_bytes() == private


@pytest.mark.parametrize("host", ["-oProxyCommand=evil", "a\nb", "a b", "a/b", "foo;bar", "example.com.", "::1%eth0"])
def test_host_validation(host):
    with pytest.raises(SSHSetupError):
        _host(host)


@pytest.mark.parametrize("user", ["-oProxyCommand=evil", "root@host", "a b", "a\nb", "a;evil", "a\\b"])
def test_user_validation(user):
    with pytest.raises(SSHSetupError):
        _profile("localhost", user, 22, GITHUB_HOST_KEY, GITHUB_FINGERPRINT)


def test_ed25519_pin_and_matching_fingerprint():
    assert _public_key(GITHUB_HOST_KEY)[1] == GITHUB_FINGERPRINT
    assert _profile("127.0.0.1", "my-user", 2222, GITHUB_HOST_KEY + " trusted admin", GITHUB_FINGERPRINT)["host_key"] == GITHUB_HOST_KEY
    assert _profile("::1", "user", 22, GITHUB_HOST_KEY, GITHUB_FINGERPRINT)["host"] == "::1"
    with pytest.raises(SSHSetupError, match="fingerprint"):
        _profile("localhost", "user", 22, GITHUB_HOST_KEY, "SHA256:wrong")
    for bad in ["ssh-rsa xxx", "ssh-ed25519 AAAA", "command=x " + GITHUB_HOST_KEY, GITHUB_HOST_KEY + "\n" + GITHUB_HOST_KEY]:
        with pytest.raises(SSHSetupError):
            _public_key(bad)
    for invalid_port in [True, 0, 65536, "22"]:
        with pytest.raises(SSHSetupError):
            _profile("localhost", "user", invalid_port, GITHUB_HOST_KEY, GITHUB_FINGERPRINT)


@pytest.mark.asyncio
async def test_remote_profile_and_network_are_explicit_and_strict(setup, monkeypatch):
    await setup.initialize()
    with pytest.raises(SSHSetupError):
        await setup.test_github()
    await setup.save_remote("EXAMPLE.test", "developer", 2222, GITHUB_HOST_KEY, GITHUB_FINGERPRINT)
    profile = (await SSHSetup(setup.root).status())["remote_profile"]
    assert profile == {"host": "example.test", "user": "developer", "port": 2222, "fingerprint": GITHUB_FINGERPRINT}
    original = setup._command
    calls = []

    async def mocked(name, args, **kw):
        if name != "ssh":
            return await original(name, args, **kw)
        calls.append(args)
        known_hosts = next(a.split("=", 1)[1] for a in args if a.startswith("UserKnownHostsFile="))
        assert (setup.root / known_hosts).read_text() == "[example.test]:2222 " + GITHUB_HOST_KEY + "\n"
        assert args[args.index("-i") + 1] == "remote/id_ed25519"
        assert "StrictHostKeyChecking=yes" in args and "GlobalKnownHostsFile=none" in args
        assert "IdentityAgent=none" in args and "PasswordAuthentication=no" in args
        assert args[-2:] == ["example.test", "echo AXON_SSH_OK"]
        return SimpleNamespace(returncode=0, stdout="AXON_SSH_OK\n", stderr="")
    monkeypatch.setattr(setup, "_command", mocked)
    assert (await setup.test_remote())["ok"]
    assert len(calls) == 1
    assert not list(setup.root.glob("known-*"))
    assert not list(setup.root.glob("config-*"))


@pytest.mark.asyncio
async def test_github_auth_requires_success_marker_and_pinned_host(setup, monkeypatch):
    await setup.enable_github()
    original = setup._command
    marker = False

    async def mocked(name, args, **kw):
        if name != "ssh":
            return await original(name, args, **kw)
        known_hosts = next(a.split("=", 1)[1] for a in args if a.startswith("UserKnownHostsFile="))
        assert (setup.root / known_hosts).read_text() == "github.com " + GITHUB_HOST_KEY + "\n"
        assert args[args.index("-i") + 1] == "github/id_ed25519"
        assert args[-2:] == ["--", "github.com"] and "-T" in args
        return SimpleNamespace(returncode=1, stdout="", stderr=(
            "Hi alice! You've successfully authenticated, but GitHub does not provide shell access.\n" if marker else "Permission denied (publickey)."))
    monkeypatch.setattr(setup, "_command", mocked)
    assert not (await setup.test_github())["ok"]
    marker = True
    assert (await setup.test_github())["ok"]


@pytest.mark.asyncio
async def test_link_storage_and_key_rejected(setup, tmp_path):
    # Hardlinks need no Windows Developer Mode/natively elevated symlink rights.
    await setup.initialize()
    private = setup.root / "remote" / "id_ed25519"
    alias = tmp_path.resolve() / "identity-link"
    os.link(private, alias)
    with pytest.raises(SSHSetupError, match="unsafe"):
        await setup.status()
    alias.unlink()
    if os.name != "nt":
        linked = tmp_path.resolve() / "linked-root"
        linked.symlink_to(setup.root, target_is_directory=True)
        with pytest.raises(SSHSetupError, match="unsafe"):
            await SSHSetup(linked).status()


@pytest.mark.asyncio
async def test_native_ssh_config_aliases_persist_isolated_trust(setup):
    initial = await setup.initialize()
    assert (await setup.status())["config_path"] is None
    github = await setup.enable_github()
    config_path = Path(github["config_path"])
    assert config_path == setup.root / "axon_ssh_config"
    assert "Host axon-github" in config_path.read_text()
    assert "Host axon-remote" not in config_path.read_text()
    remote_pin, remote_fingerprint = _public_key(initial["remote_public_key"])
    assert remote_pin != GITHUB_HOST_KEY
    updated = await setup.save_remote("example.test", "tester", 2222, remote_pin, remote_fingerprint)
    assert updated["config_path"] == str(config_path)
    assert len(list(setup.root.glob("axon_known_*"))) == 2  # immutable pins for old and new configs
    for alias, host, user, port in (("axon-github", "github.com", "git", "22"), ("axon-remote", "example.test", "tester", "2222")):
        native = await setup._command("ssh", ["-G", "-F", str(config_path), alias])
        assert native.returncode == 0
        assert f"hostname {host}\n" in native.stdout.replace("\r\n", "\n")
        assert f"user {user}\n" in native.stdout.replace("\r\n", "\n")
        assert f"port {port}\n" in native.stdout.replace("\r\n", "\n")
        assert f"hostkeyalias {alias}\n" in native.stdout.replace("\r\n", "\n")
        trust_file = next(line.split(" ", 1)[1] for line in native.stdout.splitlines() if line.startswith("userknownhostsfile "))
        known = await setup._command("ssh-keygen", ["-F", alias, "-f", trust_file])
        assert known.returncode == 0
        expected = GITHUB_HOST_KEY if alias == "axon-github" else remote_pin
        unexpected = remote_pin if alias == "axon-github" else GITHUB_HOST_KEY
        assert f"{alias} {expected}" in known.stdout
        assert unexpected not in known.stdout
        assert "stricthostkeychecking true" in native.stdout or "stricthostkeychecking yes" in native.stdout
        assert "identityagent none" in native.stdout
    assert (await SSHSetup(setup.root).status())["config_path"] == str(config_path)


@pytest.mark.asyncio
async def test_unmanaged_existing_config_not_overwritten(setup):
    await setup.initialize()
    config_path = setup.root / "axon_ssh_config"
    # Existing user file, not app-created. Enforce mode on POSIX to specifically
    # exercise the managed-header guard rather than the private-mode guard.
    config_path.write_text("Host existing-user-config\n")
    if os.name != "nt":
        config_path.chmod(0o600)
    with pytest.raises(SSHSetupError):
        await setup.enable_github()
    assert config_path.read_text() == "Host existing-user-config\n"


@pytest.mark.skipif(os.name != "nt", reason="Win32 ACL integration only")
@pytest.mark.asyncio
async def test_windows_acl_is_fast_fail_closed_and_never_spawns_shell(setup, monkeypatch):
    import subprocess
    import time

    # These operations use native ACL APIs and must not start PowerShell or
    # any other process; actual OpenSSH validation is covered separately.
    with monkeypatch.context() as patch:
        def no_process(*args, **kwargs):
            raise AssertionError("ACL verification must not spawn subprocesses")
        patch.setattr(subprocess, "Popen", no_process)
        start = time.monotonic()
        await setup.initialize()
        await setup.enable_github()
        await setup.save_remote("example.test", "tester", 22, GITHUB_HOST_KEY, GITHUB_FINGERPRINT)
        for _ in range(10):
            assert (await setup.status())["initialized"]
        assert time.monotonic() - start < 15, "native ACL status calls must remain responsive"

    # Tamper only with the disposable test identity's ACL; the existing
    # identity must be rejected without overwriting or silently repairing it.
    key = setup.root / "remote" / "id_ed25519"
    previous = key.read_bytes()
    icacls = Path(os.environ["SystemRoot"]) / "System32" / "icacls.exe"
    result = subprocess.run([str(icacls), str(key), "/grant", "*S-1-1-0:(R)"],
                            capture_output=True, check=False, timeout=15)
    assert result.returncode == 0
    for operation in (setup.status, setup.initialize):
        with pytest.raises(SSHSetupError, match="private current-user Windows ACL"):
            await operation()
    assert key.read_bytes() == previous
