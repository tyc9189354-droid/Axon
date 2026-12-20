"""Stage independently verified Tauri candidates; never publishes a release."""
from __future__ import annotations
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from prepare_signed_updater import public_key

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "https://github.com/tyc9189354-droid/Axon/releases/download/"


def verify_signature(binary: Path, sig: Path, key: str, version: str) -> str:
    for path in (binary, sig):
        if not path.is_file() or path.is_symlink():
            raise ValueError("Missing or invalid signed candidate")
    if sig.stat().st_size > 16384:
        raise ValueError("Invalid signature size")
    encoded = sig.read_text(encoding="ascii").strip()
    decoded = base64.b64decode(encoded, validate=True)
    lines = decoded.decode("ascii").splitlines()
    if len(lines) != 4 or not lines[2].startswith("trusted comment: "):
        raise ValueError("Invalid minisign signature format")
    with tempfile.TemporaryDirectory(prefix="axon-verify-") as td:
        pub = Path(td) / "public.key"
        signature = Path(td) / "artifact.minisig"
        pub.write_bytes(base64.b64decode(public_key(key), validate=True))
        signature.write_bytes(decoded)
        # Use the independent minisign implementation, including its global
        # signature over the trusted comment, before trusting version metadata.
        subprocess.run(["minisign", "-V", "-q", "-m", str(binary.resolve()),
                        "-x", str(signature), "-p", str(pub)],
                       check=True, capture_output=True, timeout=120)
    fields = lines[2].removeprefix("trusted comment: ").split("\t")
    versions = [value.removeprefix("version:") for value in fields if value.startswith("version:")]
    if versions != [version]:
        raise ValueError("Signed version does not match release version")
    return encoded


def unique(root: Path, pattern: str) -> Path:
    paths = list(root.rglob(pattern))
    if len(paths) != 1 or not paths[0].is_file() or paths[0].is_symlink():
        raise ValueError(f"Expected exactly one candidate: {pattern}")
    return paths[0]


def stage(source: Path, destination: Path, key: str, version: str):
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
        raise ValueError("Expected a stable semantic version")
    key = public_key(key)
    windows = source / "signed-candidate-windows-x64"
    macos = source / "signed-candidate-macos-arm64"
    exe, dmg, archive = unique(windows, "*.exe"), unique(macos, "*.dmg"), unique(macos, "*.app.tar.gz")
    candidates = {
        "windows-x86_64": (exe, "Axon-windows-x64.exe"),
        "darwin-aarch64": (archive, "Axon-macos-arm64.app.tar.gz"),
    }
    manifest = {"version": version, "platforms": {}}
    signatures = {}
    for platform, (binary, name) in candidates.items():
        signature = binary.with_name(binary.name + ".sig")
        signatures[name] = verify_signature(binary, signature, key, version)
        manifest["platforms"][platform] = {"url": RELEASE + f"v{version}/{name}",
                                            "signature": signatures[name]}
    # All cryptographic checks must pass before a manifest is emitted.
    destination.mkdir(exist_ok=False, parents=True)
    for binary, name in candidates.values():
        shutil.copyfile(binary, destination / name)
        (destination / (name + ".sig")).write_text(signatures[name] + "\n", encoding="ascii")
    shutil.copyfile(dmg, destination / "Axon-macos-arm64.dmg")
    (destination / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    hashes = []
    for path in sorted(destination.iterdir()):
        with path.open("rb") as stream:
            hashes.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {path.name}")
    (destination / "SHA256SUMS.txt").write_text("\n".join(hashes) + "\n", encoding="ascii")
    print("Both update signatures and signed versions verified; candidate manifest staged. Nothing published.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    version = json.loads((ROOT / "src-tauri/tauri.conf.json").read_text())["version"]
    stage(args.source, args.destination, os.environ["AXON_UPDATER_PUBLIC_KEY"], version)
