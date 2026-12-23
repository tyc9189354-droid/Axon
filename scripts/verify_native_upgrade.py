"""Verify two signed release stages, then exercise native replacement on hosted CI.

Linux prepare independently authenticates bytes and signed versions using
minisign, and emits a digest-pinned plan. Native test accepts that plan only
from the same trusted CI run. Both full stages are rehashed before executing.
This verifies installer/application replacement and real sidecar data; it
does not certify Tauri's GUI/network updater or publisher/notarization.
Never run on a user's machine: NSIS writes the current user's registry.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import uuid

import macos_signing
import smoke_installer_runtime as smoke
from desktop_release import validate_binary
from prepare_signed_updater import public_key
from signed_release import RELEASE, check_packaged_bundle, require_signature, unique, verify_signature

PAYLOADS = {
    "windows-x86_64": "Axon-windows-x64.exe",
    "darwin-aarch64": "Axon-macos-arm64.app.tar.gz",
}
ARCH_PLATFORM = {"windows-x64": "windows-x86_64", "macos-arm64": "darwin-aarch64"}
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
PLAN_KIND = "verified-signed-upgrade-v1"
PLATFORM_PLAN_KIND = "verified-signed-platform-upgrade-v1"
REPORT_KIND = "native-install-data-preservation-v1"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def version_tuple(value):
    require(isinstance(value, str) and VERSION.fullmatch(value), "Invalid release SemVer")
    fields = tuple(map(int, value.split(".")))
    # NSIS/Windows file version fields are uint16.
    require(all(field <= 65535 for field in fields), "Release SemVer exceeds native bounds")
    return fields


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_json(path: Path):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 65536,
            "Invalid JSON metadata file")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "Duplicate JSON key")
            result[key] = value
        return result
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def write_json(path, value):
    # Never replace prior reports, even after failure.
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


def release_layout(arch=None):
    platforms = PAYLOADS if arch is None else {ARCH_PLATFORM[arch]: PAYLOADS[ARCH_PLATFORM[arch]]}
    filenames = set(platforms.values())
    filenames.update(name + ".sig" for name in platforms.values())
    if "darwin-aarch64" in platforms:
        filenames.add("Axon-macos-arm64.dmg")
    filenames.update(("latest.json", "SHA256SUMS.txt"))
    return platforms, filenames


def stage_platform(bundle, version, output, arch):
    """Copy one ephemeral CI platform bundle, not a verified stable release."""
    version_tuple(version)
    check_packaged_bundle(bundle, arch)
    if arch == "windows-x64":
        binary = unique(bundle / "nsis", "*.exe")
    elif arch == "macos-arm64":
        binary = unique(bundle / "macos", "*.app.tar.gz")
    else:
        raise ValueError("Unsupported platform")
    native = ARCH_PLATFORM[arch]
    name = PAYLOADS[native]
    signature = require_signature(binary).read_text(encoding="ascii").strip()
    output.mkdir(exist_ok=False, parents=True)
    shutil.copyfile(binary, output / name)
    (output / (name + ".sig")).write_text(signature + "\n", encoding="ascii")
    if arch == "macos-arm64":
        shutil.copyfile(unique(bundle / "dmg", "*.dmg"), output / "Axon-macos-arm64.dmg")
    write_json(output / "latest.json", {"version": version, "platforms": {
        native: {"url": RELEASE + f"v{version}/{name}", "signature": signature}}})
    (output / "SHA256SUMS.txt").write_text("".join(
        f"{digest(path)}  {path.name}\n" for path in sorted(output.iterdir())), encoding="ascii")
    inventory(output, arch)
    print("Ephemeral platform stage prepared; independent verification still required.")


def inventory(directory, arch=None):
    platforms, filenames = release_layout(arch)
    require(directory.is_dir() and not directory.is_symlink(), "Invalid release stage")
    entries = list(directory.iterdir())
    require({p.name for p in entries} == filenames, "Unexpected release stage files")
    require(all(p.is_file() and not p.is_symlink() and p.stat().st_size > 0 for p in entries),
            "Missing, empty or linked release file")
    require((directory / "SHA256SUMS.txt").stat().st_size <= 4096, "Oversized checksum metadata")
    hashes = {p.name: digest(p) for p in entries}
    expected = "".join(f"{hashes[name]}  {name}\n" for name in sorted(filenames - {"SHA256SUMS.txt"}))
    require((directory / "SHA256SUMS.txt").read_text(encoding="ascii") == expected,
            "Stage checksum mismatch")
    manifest = read_json(directory / "latest.json")
    require(isinstance(manifest, dict) and set(manifest).issubset({"version", "platforms", "notes", "pub_date"})
            and {"version", "platforms"}.issubset(manifest), "Invalid release manifest")
    version = manifest["version"]
    version_tuple(version)
    require(isinstance(manifest["platforms"], dict) and set(manifest["platforms"]) == set(platforms),
            "Unexpected manifest platforms")
    for key, name in platforms.items():
        sig_path = directory / (name + ".sig")
        require(sig_path.stat().st_size <= 16384, "Invalid signature metadata size")
        signature = sig_path.read_text(encoding="ascii").strip()
        expected_entry = {"url": RELEASE + f"v{version}/{name}", "signature": signature}
        # A platform-only Windows plan may authenticate the separate immutable
        # Windows release namespace. Dual-platform plans retain exact v tags.
        allowed = [expected_entry]
        if arch == "windows-x64":
            allowed.append({**expected_entry, "url": RELEASE + f"windows-v{version}/{name}"})
        require(manifest["platforms"][key] in allowed, "Manifest path/signature mismatch")
    if "windows-x86_64" in platforms:
        validate_binary(directory / "Axon-windows-x64.exe", "Axon-windows-x64.exe")
    if "darwin-aarch64" in platforms:
        validate_binary(directory / "Axon-macos-arm64.dmg", "Axon-macos-arm64.dmg")
        with (directory / "Axon-macos-arm64.app.tar.gz").open("rb") as stream:
            require(stream.read(2) == b"\x1f\x8b", "Expected a gzip updater archive")
    return {"version": version, "files": hashes}


def key_fingerprint(key):
    return hashlib.sha256(public_key(key).encode("ascii")).hexdigest()


def authenticate(directory, metadata, key, arch=None):
    # Every platform update binary and signed version, not only the local OS.
    for name in release_layout(arch)[0].values():
        verify_signature(directory / name, directory / (name + ".sig"), key, metadata["version"])


def prepare_plan(previous, candidate, key, arch=None):
    old, new = inventory(previous, arch), inventory(candidate, arch)
    require(version_tuple(old["version"]) < version_tuple(new["version"]),
            "Upgrade must move to a strictly newer version")
    authenticate(previous, old, key, arch)
    authenticate(candidate, new, key, arch)
    result = {"schema": 1, "kind": PLAN_KIND if arch is None else PLATFORM_PLAN_KIND,
              "key_sha256": key_fingerprint(key), "previous": old, "candidate": new}
    if arch is not None:
        result["platform"] = arch
    return result


def check_plan(plan, previous, candidate, key, arch=None):
    fields = {"schema", "kind", "key_sha256", "previous", "candidate"}
    if arch is not None:
        fields.add("platform")
    require(isinstance(plan, dict) and set(plan) == fields
            and type(plan["schema"]) is int and plan["schema"] == 1
            and plan["kind"] == (PLAN_KIND if arch is None else PLATFORM_PLAN_KIND)
            and plan.get("platform") == arch and plan["key_sha256"] == key_fingerprint(key),
            "Invalid upgrade verification plan")
    old, new = inventory(previous, arch), inventory(candidate, arch)
    require(plan["previous"] == old and plan["candidate"] == new,
            "Release bytes/versions differ from independently verified plan")
    require(version_tuple(old["version"]) < version_tuple(new["version"]),
            "Upgrade must move to a strictly newer version")
    return old["version"], new["version"]


def hosted_root():
    # Windows installers touch registry/OS state and require a disposable
    # GitHub-hosted runner. macOS upgrade tests only extract Axon.app into an
    # isolated RUNNER_TEMP directory with a temporary HOME, so self-hosted macOS
    # runners are also permitted.
    allowed_envs = {"github-hosted", "self-hosted"} if sys.platform == "darwin" else {"github-hosted"}
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") in allowed_envs,
            "Native upgrade testing requires a disposable GitHub-hosted runner")
    value = os.environ.get("RUNNER_TEMP")
    require(value and Path(value).is_absolute(), "Expected absolute hosted runner temp path")
    root = Path(value).resolve(strict=True)
    require(root.is_dir(), "Invalid hosted temp root")
    return root


def current_platform():
    machine = platform.machine().lower()
    if sys.platform == "win32" and machine in {"amd64", "x86_64"}:
        return "windows-x64"
    if sys.platform == "darwin" and machine in {"arm64", "aarch64"}:
        return "macos-arm64"
    raise ValueError("Native upgrade requires Windows x64 or Apple Silicon macOS")


def windows_exe_version(executable):
    # Query the actual installed executable's native version resource, not
    # just artifact metadata. Never launch the desktop on a real user profile.
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    code = (
        "$ErrorActionPreference='Stop';"
        "$version=[System.Diagnostics.FileVersionInfo]::GetVersionInfo($env:AXON_TEST_EXE);"
        "Write-Output ('{0}.{1}.{2}' -f $version.ProductMajorPart,$version.ProductMinorPart,$version.ProductBuildPart)"
    )
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", code],
                            env={**os.environ, "AXON_TEST_EXE": str(executable)}, check=True,
                            capture_output=True, text=True, timeout=30)
    return result.stdout.strip()


def windows_install(stage, destination, version):
    installer = (stage / PAYLOADS["windows-x86_64"]).resolve(strict=True)
    # NSIS /D= must be last and unquoted, even for spaces. The command-line
    # string is handed directly to CreateProcess, not a shell.
    require(not any(c in str(destination) for c in ('"', '\r', '\n')), "Unsafe installer path")
    command = subprocess.list2cmdline([str(installer)]) + " /S /D=" + str(destination)
    subprocess.run(command, check=True, shell=False, timeout=300)
    executable = destination / "axon.exe"
    require(executable.is_file() and not executable.is_symlink(), "Missing installed Axon executable")
    require(windows_exe_version(executable) == version, "Installed Windows version differs from signed manifest")
    return destination / "installer-runtime", executable


def extract_mac_archive(archive, destination):
    # Only accept the expected app tree. The standard data filter prevents
    # escaping links and special devices; normal internal symlinks remain
    # allowed. Archive is already verified by the plan before this step.
    count, size = 0, 0
    with tarfile.open(archive, mode="r:gz") as tar:
        def valid(member, path):
            nonlocal count, size
            parts = PurePosixPath(member.name).parts
            require(bool(parts) and parts[0] == "Axon.app" and ".." not in parts,
                    "Unexpected updater archive path")
            count += 1
            size += member.size
            require(count <= 250000 and size <= 20 * 1024**3, "Updater archive exceeds extraction bounds")
            return tarfile.data_filter(member, path)
        tar.extractall(destination, filter=valid)


def mac_install(stage, destination, version, scratch):
    # macOS updater payload is the signed .app.tar.gz, not the graphical DMG.
    with tempfile.TemporaryDirectory(prefix="extract-", dir=scratch) as temp:
        temp = Path(temp)
        extract_mac_archive(stage / PAYLOADS["darwin-aarch64"], temp)
        app = temp / "Axon.app"
        require(app.is_dir() and not app.is_symlink(), "Expected signed Axon app bundle")
        macos_signing.verify_app(app)
        with (app / "Contents/Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        require(info.get("CFBundleIdentifier") == "com.axon.studio"
                and info.get("CFBundleShortVersionString") == version, "Unexpected macOS app/version")
        name = info.get("CFBundleExecutable")
        require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]+", name),
                "Unexpected app executable name")
        # Replace only the disposable application in the temp install root,
        # never merge two app bundles (old files may remain).
        if destination.exists():
            require(destination.is_dir() and not destination.is_symlink(), "Invalid previous app")
            shutil.rmtree(destination)
        shutil.move(app, destination)
    macos_signing.verify_app(destination)
    executable = destination / "Contents/MacOS" / name
    require(executable.is_file() and not executable.is_symlink(), "Missing app executable")
    return destination / "Contents/Resources/installer-runtime", executable


def ssh_identity_snapshot(home):
    # All SSH keys in this fixture were generated in the isolated HOME.
    # Verify exact private *and* public key bytes without printing them.
    if sys.platform == "win32":
        ssh_root = home / "Axon/ssh"
    elif sys.platform == "darwin":
        ssh_root = home / "Library/Application Support/Axon/ssh"
    else:
        ssh_root = home / ".local/share/Axon/ssh"
    identities = {}
    for name in ("remote", "github"):
        for filename in ("id_ed25519", "id_ed25519.pub"):
            path = ssh_root / name / filename
            smoke.require(path.is_file() and not path.is_symlink(), "Missing or linked SSH fixture identity")
            identities[f"{name}/{filename}"] = digest(path)
    return identities


def exercise_upgrade(install, old_stage, new_stage, old_version, new_version, root):
    # Actual fixture is established by the old installed sidecar BEFORE
    # replacement, then recovered by the new installed sidecar. Use Phase 13
    # harness helpers rather than mock API responses or checking only files.
    data_home = root / "isolated-home"
    data_home.mkdir()
    (data_home / "tmp").mkdir()
    workspace = data_home / "data" / "workspace"
    database = workspace / "axon.sqlite"
    thread = str(uuid.uuid4())
    old_runtime, old_executable = install(old_stage, old_version)
    old_hash = digest(old_executable)
    with smoke.session(old_runtime, data_home) as first:
        smoke.require(database.is_file(), "Old runtime did not create workspace")
        (workspace / smoke.SOURCE).write_text(smoke.CONTENTS, encoding="utf-8")
        (workspace / smoke.PROJECT).write_bytes(b"Existing local project fixture.\n")
        initialized = first.action("initialize")
        smoke.require(initialized["initialized"] and initialized["github_public_key"] is None,
                      "Fresh disposable profile was not initialized correctly.")
        github = first.action("enable_github")
        smoke.require(bool(github["github_public_key"]) and github["github_public_key"] != initialized["remote_public_key"],
                      "Separate GitHub identity was not created.")
        keys = first.action("finish")
        smoke.require(keys["completed"], "SSH onboarding state was not persisted.")
        state = first.create_checkpoint(thread)
        artifact_path = state["artifacts"][0]["rel_path"]
        artifact = first.artifact(artifact_path)
        smoke.require(smoke.CONTENTS.strip().encode() in artifact, "Missing Reader artifact evidence.")
        previous_token = first.token
    before = smoke.audit_snapshot(database)
    before_keys = ssh_identity_snapshot(data_home)
    smoke.require(bool(before), "Expected old persisted audit history")
    # Install into SAME path, with old backend stopped and fixture intact.
    new_runtime, new_executable = install(new_stage, new_version)
    smoke.require(new_runtime == old_runtime and new_executable == old_executable,
                  "Upgrade did not use the same installation location")
    smoke.require(digest(new_executable) != old_hash, "Installed executable was not replaced")
    with smoke.session(new_runtime, data_home) as second:
        second.request("/api/skills", token=previous_token, expected=401)
        recovered = second.state(thread)
        recovered_keys = json.loads(second.request("/api/ssh/status"))
        smoke.check_preserved_state(state, recovered, keys, recovered_keys)
        smoke.require(second.artifact(artifact_path) == artifact, "Existing artifact changed")
        smoke.require((workspace / smoke.SOURCE).read_text(encoding="utf-8") == smoke.CONTENTS
                      and (workspace / smoke.PROJECT).read_bytes() == b"Existing local project fixture.\n",
                      "Existing workspace files changed")
    smoke.require(smoke.audit_snapshot(database) == before, "Existing audit history changed")
    smoke.require(ssh_identity_snapshot(data_home) == before_keys, "Existing SSH identity bytes changed")


def native_test(previous, candidate, plan_path, key, report, scope=None):
    root = hosted_root()
    arch = current_platform()
    require(scope is None or scope == arch, "Platform plan cannot execute on another architecture")
    plan_hash = digest(plan_path)
    plan = read_json(plan_path)
    old_version, new_version = check_plan(plan, previous, candidate, key, scope)
    # Re-authenticate locally if an independent minisign is already available.
    # Normal workflow trust still requires Linux issued plan + immutable artifacts.
    if shutil.which("minisign"):
        authenticate(previous, plan["previous"], key, scope)
        authenticate(candidate, plan["candidate"], key, scope)
    require(not report.exists() and not report.is_symlink(), "Upgrade report already exists")
    with tempfile.TemporaryDirectory(prefix="Axon upgrade ", dir=root) as temp:
        temp = Path(temp).resolve()
        destination = temp / ("Axon" if arch == "windows-x64" else "Axon.app")
        if arch == "windows-x64":
            def install(stage, version):
                return windows_install(stage, destination, version)
        else:
            def install(stage, version):
                return mac_install(stage, destination, version, temp)
        exercise_upgrade(install, previous, candidate, old_version, new_version, temp)
    require(digest(plan_path) == plan_hash, "Upgrade plan changed during execution")
    write_json(report, {"schema": 1, "kind": REPORT_KIND if scope is None else "ephemeral-platform-upgrade-v1", "platform": arch,
                        "previous_version": old_version, "candidate_version": new_version,
                        "plan_sha256": plan_hash, "passed": True})
    print(f"{arch}: native signed install/replacement and real sidecar state preservation passed.")
    print("No native Tauri GUI/network updater, OS publisher signature or Apple notarization was certified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    stage_parser = commands.add_parser("stage-platform")
    stage_parser.add_argument("--platform", choices=tuple(ARCH_PLATFORM), required=True)
    stage_parser.add_argument("--bundle", type=Path, required=True)
    stage_parser.add_argument("--version", required=True)
    stage_parser.add_argument("--output", type=Path, required=True)
    for action in ("prepare", "test"):
        command = commands.add_parser(action)
        command.add_argument("--previous", type=Path, required=True)
        command.add_argument("--candidate", type=Path, required=True)
        command.add_argument("--plan", type=Path, required=True)
        command.add_argument("--platform", choices=tuple(ARCH_PLATFORM))
        if action == "test":
            command.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "stage-platform":
        stage_platform(args.bundle, args.version, args.output, args.platform)
    else:
        key = os.environ["AXON_UPDATER_PUBLIC_KEY"]
        if args.action == "prepare":
            write_json(args.plan, prepare_plan(args.previous, args.candidate, key, args.platform))
            print("Both stages and signed versions independently verified; upgrade plan written.")
        else:
            native_test(args.previous, args.candidate, args.plan, key, args.report, args.platform)


if __name__ == "__main__":
    main()
