# First-launch SSH setup (Windows and macOS)

After the native Axon window obtains an authenticated local sidecar connection, it opens SSH setup until completed. The wizard is also available from the SSH setup button afterward. Normal browser development does not enable SSH onboarding APIs or native actions.

## What is automatic

- Detect trusted system OpenSSH Client and generate an Axon-specific Ed25519 remote identity in native OpenSSH format using the locked cryptography library when first launching with a client present. Retry after installing OpenSSH if missing. Existing identities are reused, never overwritten. A separate GitHub identity is created only after the user chooses Generate GitHub key.
- Store SSH state outside the agent workspace: Windows `%LOCALAPPDATA%/Axon/ssh`, macOS `~/Library/Application Support/Axon/ssh`. Private directories/files must be current-user-only (Windows native handle-based ACL, Unix permissions), with linked or unsafe storage rejected. The generated keys are unencrypted for noninteractive SSH; operating-system profile isolation is essential. They are not exported, included in artifacts, or sent to models. Never share the private key; revoke an authorized public key at its destination if the identity is compromised.
- The app stores onboarding completion and the saved remote profile, including its pinned host key. The first launch does not log in to external hosts, register a GitHub key, change system services/firewalls, or modify existing `~/.ssh/config`, `authorized_keys`, Git remotes or existing user keys.
- Setup is resumable, and finishing records only that the user completed the wizard, not that external authentication or inbound connectivity was verified.

## GitHub (optional)

Generate the separate GitHub key, copy its public key, then open GitHub's key settings and authorize it with the intended account. Click Test GitHub connection for a single bounded authentication probe. Axon pins GitHub's officially published Ed25519 host key and does not silently accept changed host keys. If it changes, review the [official fingerprints](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints) through a trusted channel and update Axon's pin through a reviewed release. GitHub registration needs the user's own account authorization; the app does not request a GitHub password or token or automatically push code.

## Remote host

Obtain the administrator's verified Ed25519 host public key and its SHA256 fingerprint through an independent trusted channel. Add the Axon remote public key to the intended remote account with the administrator's approval. Enter hostname/IP, username, port, the host public key and matching fingerprint, then save. No network request occurs when saving. Test saved remote connection performs a bounded public-key-only SSH handshake against the exact pin and a fixed harmless echo; no arbitrary command, SSH forwarding, user config/agent, password or host-key auto-accept. A profile is not a general remote command-execution capability for the model; remote execution/Git operations beyond this setup are outside the existing restricted Coder scope.

## Reuse the app-owned SSH configuration

After saving a pinned remote profile or opting in to GitHub, the wizard displays the path of Axon's private `axon_ssh_config`. With OpenSSH, use `ssh -F "CONFIG_PATH" axon-remote` to connect to the saved remote (replace CONFIG_PATH with the displayed path). For GitHub, use `ssh -T -F "CONFIG_PATH" axon-github` after registering the public key. For Git, use a repository-specific SSH command pointing to this config and the `axon-github` SSH URL alias; existing repositories and global Git/SSH configuration are never changed. The aliases use distinct app-owned identities and strict pinned host keys. Unusual paths with characters interpreted by OpenSSH are not exported; the wizard's isolated probes remain available. No private keys are copied to the clipboard.

## SSH Server (incoming connections)

An SSH server permits other devices to access the OS account, not just Axon. It is managed by the operating system; the app checks only for a loopback SSH identification banner on port 22 and offers a fixed native settings shortcut. A banner is not proof of authenticated or external reachability; a different configured port will not be detected. No automatic privilege elevation, firewall rule, service start, remote login change, password setting or authorized_keys edit is performed.

- Windows: use Optional Features to install OpenSSH Client/Server if absent, configure the OpenSSH SSH Server service in Services, and limit inbound firewall scope to intended trusted devices/networks. Installation may create an inbound port 22 firewall rule; inspect it before exposing SSH. Configure allowed accounts and authorize only the connecting device's public key, not Axon's outgoing private key. Administrator accounts may need the OS-managed administrators_authorized_keys file. Follow [Microsoft's OpenSSH instructions](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse).
- macOS: System Settings > General > Sharing > Remote Login. Choose only intended users and leave full disk access off unless independently necessary. Follow [Apple's Remote Login instructions](https://support.apple.com/guide/mac-help/allow-a-remote-computer-to-access-your-mac-mchlp1066/mac).
- Independently verify the server host fingerprint on the connecting device, restrict access to trusted local/VPN networks, prefer key authentication, and turn the service off when not needed. Do not expose SSH to the public internet just to complete setup.

The settings shortcut only opens the relevant OS settings; the user retains administrative consent and can choose not to enable inbound SSH. Neither SSH Server setup nor GitHub registration can be completed on behalf of the user's OS/account by an unattended installer.

## Verification

```sh
cd backend
uv run --locked pytest -q ssh_tests
# With frontend built and Chromium available:
uv run --locked pytest -q ssh_e2e
```

SSH tests use temporary app data directories, local key generation, offline/mocked network boundaries and a test-only native IPC stub for the real production browser UI. They do not turn on OS Remote Login, expose an inbound port, or contact GitHub. Actual account registration, remote-host authorization and administrator-managed server activation must be checked by the owner on their target devices.

Windows uses in-process Win32 security descriptor APIs to check owner and each allowed ACE on every operation, without PowerShell process startup or a stale ACL cache. Fresh objects receive a protected user-only DACL; existing unsafe permissions are rejected without repair.
