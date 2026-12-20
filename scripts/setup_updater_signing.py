"""Maintainer-only, one-time local provisioning of protected GitHub Secrets.

Run on your trusted computer, not on a CI runner or shared remote machine.
Never prints a private key or passphrase, never stores either in the repo.
Requires a private key generated with the Tauri CLI outside the checkout.
"""
import argparse
import getpass
import json
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys
import base64

from prepare_signed_updater import public_key

ROOT = Path(__file__).resolve().parents[1]
REPO = "tyc9189354-droid/Axon"
ENV = "desktop-signing"
KEY = "TAURI_SIGNING_PRIVATE_KEY"
PASSWORD = "TAURI_SIGNING_PRIVATE_KEY_PASSWORD"
PUBLIC = "AXON_UPDATER_PUBLIC_KEY"


def run(command, **kwargs):
    result = subprocess.run(command, check=False, capture_output=True, **kwargs)
    if result.returncode:
        raise RuntimeError("Maintainer setup failed; inspect GitHub environment settings securely.")
    return result.stdout


def acl_module():
    spec = importlib.util.spec_from_file_location("windows_acl", ROOT / "backend/app/ssh/windows_acl.py")
    acl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(acl)
    return acl


def generate_key(path: Path, node: str):
    # Require a new directory so we never rewrite ACLs for unrelated files.
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise RuntimeError("Run key generation interactively on your trusted computer")
    private = path.expanduser().absolute()
    parent = private.parent.resolve()
    if parent.is_relative_to(ROOT) or parent.exists() or private.name in ("", ".", ".."):
        raise ValueError("Use a new dedicated key directory outside the repository")
    parent.mkdir(mode=0o700)
    if os.name == "nt":
        acl_module().private_acl([parent], initialize_directory=True)
    cli = ROOT / "node_modules/@tauri-apps/cli/tauri.js"
    env = {key: value for key, value in os.environ.items()
           if key not in ("CI", "TAURI_SIGNING_PRIVATE_KEY", "TAURI_SIGNING_PRIVATE_KEY_PATH",
                          "TAURI_SIGNING_PRIVATE_KEY_PASSWORD")}
    print("Create a strong non-empty key password in the Tauri prompt. Keep a separate secure backup.")
    old_umask = os.umask(0o077)
    try:
        subprocess.run([node, str(cli), "signer", "generate", "-w", str(parent / private.name)],
                       env=env, check=True)
    finally:
        os.umask(old_umask)
    private = parent / private.name
    if os.name == "nt":
        acl_module().private_acl([private], initialize_files=True)
    else:
        private.chmod(0o600)
    return private


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("private_key", type=Path, help="Tauri private key path outside the checkout")
    parser.add_argument("--generate", action="store_true", help="Generate in a NEW private directory before configuring GitHub")
    parser.add_argument("--generate-only", action="store_true", help="Generate locally without contacting GitHub")
    args = parser.parse_args()
    gh, node = shutil.which("gh"), shutil.which("node")
    if not node:
        raise RuntimeError("Install Node and the repository npm dependencies on your maintainer computer")
    if args.generate_only or args.generate:
        if not args.generate_only:
            if not gh:
                raise RuntimeError("Install GitHub CLI first")
            run([gh, "auth", "status"])
        private = generate_key(args.private_key, node)
        if args.generate_only:
            print("Key generated; back it up securely. Run this helper again without --generate-only to configure GitHub.")
            return
    else:
        private = args.private_key.expanduser().resolve(strict=True)
    if private.is_relative_to(ROOT) or not private.is_file() or args.private_key.is_symlink():
        raise ValueError("Use a private key outside the checkout")
    if os.name == "nt":
        acl_module().private_acl([private.parent, private])
    elif private.stat().st_mode & 0o077 or private.parent.stat().st_mode & 0o077:
        raise ValueError("Restrict the private key and its containing directory to your account")
    public = Path(str(private) + ".pub")
    pub = public_key(public.read_text())
    if not gh or not node:
        raise RuntimeError("Install GitHub CLI and Node on your maintainer computer only")
    run([gh, "auth", "status"])
    secret_names = {x["name"] for x in json.loads(run([gh, "secret", "list", "--repo", REPO, "--env", ENV, "--json", "name"]))}
    var_names = {x["name"] for x in json.loads(run([gh, "variable", "list", "--repo", REPO, "--env", ENV, "--json", "name"]))}
    if {KEY, PASSWORD} & secret_names or PUBLIC in var_names:
        raise RuntimeError("Signing settings already exist. No rotation or overwrite is performed.")
    password = getpass.getpass("Tauri signing key password (not stored in the repository): ")
    if not password:
        raise ValueError("Use a password-protected private key")
    # Check that the password opens the key without including a password in
    # command-line args, logs, source, or temporary files.
    cli = ROOT / "node_modules/@tauri-apps/cli/tauri.js"
    with tempfile.TemporaryDirectory(prefix="axon-sign-check-") as td:
        sample_path = Path(td) / "sample"
        sample_path.write_bytes(b"Axon maintainer signing test")
        run([node, str(cli), "signer", "sign", "--app-version", "0.0.1", str(sample_path)],
            env=os.environ | {"TAURI_SIGNING_PRIVATE_KEY_PATH": str(private),
                              "TAURI_SIGNING_PRIVATE_KEY_PASSWORD": password})
        # Detect mismatched public/private key IDs before provisioning. CI
        # independently verifies the complete signature against the public key.
        signature = base64.b64decode(Path(str(sample_path) + ".sig").read_text().strip(), validate=True).decode("ascii").splitlines()
        public_bytes = base64.b64decode(base64.b64decode(pub).decode("ascii").splitlines()[1])
        signature_bytes = base64.b64decode(signature[1], validate=True)
        if len(signature_bytes) != 74 or signature_bytes[2:10] != public_bytes[2:10]:
            raise ValueError("Public key does not match the private signing key")
    # Stream secrets to gh via stdin; never display or pass as command arguments.
    run([gh, "secret", "set", KEY, "--repo", REPO, "--env", ENV], input=private.read_bytes())
    run([gh, "secret", "set", PASSWORD, "--repo", REPO, "--env", ENV], input=password.encode())
    run([gh, "variable", "set", PUBLIC, "--repo", REPO, "--env", ENV, "--body", pub])
    print("Protected environment configured. Keep an encrypted backup of the signing key.")
    print("If a prior attempt was interrupted, review the environment rather than overwriting secrets.")


if __name__ == "__main__":
    main()
