"""Generate a build-only Tauri config from the maintainer's public key."""
import argparse
import base64
import json
import os
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "https://github.com/tyc9189354-droid/Axon/releases/latest/download/latest.json"
WINDOWS_ENDPOINT = "https://raw.githubusercontent.com/tyc9189354-droid/Axon/windows-stable-feed/latest.json"
MACOS_ENDPOINT = "https://raw.githubusercontent.com/tyc9189354-droid/Axon/macos-stable-feed/latest.json"


def public_key(text: str) -> str:
    value = text.strip()
    decoded = base64.b64decode(value, validate=True).decode("ascii").splitlines()
    if len(decoded) != 2 or not decoded[0].startswith("untrusted comment: minisign public key: "):
        raise ValueError("Invalid Tauri public key")
    if len(base64.b64decode(decoded[1], validate=True)) != 42:
        raise ValueError("Invalid minisign public key")
    return value


def release_version(root: Path = ROOT) -> str:
    """Check stable version identity across the native and frontend manifests."""
    native = json.loads((root / "src-tauri/tauri.conf.json").read_text())["version"]
    cargo = tomllib.loads((root / "src-tauri/Cargo.toml").read_text())["package"]["version"]
    frontend = json.loads((root / "package.json").read_text())["version"]
    lock = json.loads((root / "package-lock.json").read_text())
    if not isinstance(native, str) or not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", native):
        raise ValueError("Expected a stable semantic version")
    if any(version != native for version in (cargo, frontend, lock["version"], lock["packages"][""]["version"])):
        raise ValueError("Desktop, frontend and lockfile versions must match")
    return native


def main():
    parser = argparse.ArgumentParser()
    channel = parser.add_mutually_exclusive_group()
    channel.add_argument('--windows-channel', action='store_true')
    channel.add_argument('--macos-channel', action='store_true')
    args = parser.parse_args()
    release_version()
    value = public_key(os.environ["AXON_UPDATER_PUBLIC_KEY"])
    config = json.loads((ROOT / "src-tauri/tauri.installer.conf.json").read_text())
    config["bundle"]["createUpdaterArtifacts"] = True
    endpoint = WINDOWS_ENDPOINT if args.windows_channel else (MACOS_ENDPOINT if args.macos_channel else ENDPOINT)
    config["plugins"] = {"updater": {"pubkey": value, "endpoints": [endpoint],
                                    "requireSignedVersion": True, "windows": {"installMode": "passive"}}}
    path = ROOT / "src-tauri/tauri.signed.generated.json"
    path.write_text(json.dumps(config, indent=2) + "\n")
    print("Signed updater build config generated. No private key is included.")


if __name__ == "__main__":
    main()
