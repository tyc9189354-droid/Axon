"""Generate a build-only Tauri config from the maintainer's public key."""
import base64
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "https://github.com/tyc9189354-droid/Axon/releases/latest/download/latest.json"


def public_key(text: str) -> str:
    value = text.strip()
    decoded = base64.b64decode(value, validate=True).decode("ascii").splitlines()
    if len(decoded) != 2 or not decoded[0].startswith("untrusted comment: minisign public key: "):
        raise ValueError("Invalid Tauri public key")
    if len(base64.b64decode(decoded[1], validate=True)) != 42:
        raise ValueError("Invalid minisign public key")
    return value


def main():
    value = public_key(os.environ["AXON_UPDATER_PUBLIC_KEY"])
    config = json.loads((ROOT / "src-tauri/tauri.installer.conf.json").read_text())
    config["bundle"]["createUpdaterArtifacts"] = True
    config["plugins"] = {"updater": {"pubkey": value, "endpoints": [ENDPOINT],
                                    "requireSignedVersion": True, "windows": {"installMode": "passive"}}}
    path = ROOT / "src-tauri/tauri.signed.generated.json"
    path.write_text(json.dumps(config, indent=2) + "\n")
    print("Signed updater build config generated. No private key is included.")


if __name__ == "__main__":
    main()
