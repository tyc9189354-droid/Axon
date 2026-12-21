"""Ad-hoc sign bundled macOS runtime code and verify the final copied app."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

# Mach-O thin and universal headers. Java class files share a FAT magic, so
# confirm the file type before signing. Static/object files are not code to sign.
MACHO_MAGICS = {bytes.fromhex(magic) for magic in (
    "feedface", "cefaedfe", "feedfacf", "cffaedfe",
    "cafebabe", "bebafeca", "cafebabf", "bfbafeca",
)}
CODE_TYPES = ("executable", "dynamically linked shared library", "bundle")


def native_code(runtime: Path) -> list[Path]:
    paths = []
    for path in sorted(runtime.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(4) not in MACHO_MAGICS:
                continue
        kind = subprocess.check_output(["/usr/bin/file", "-b", str(path)],
                                       text=True)
        if "Mach-O" in kind and any(value in kind for value in CODE_TYPES):
            paths.append(path)
    manifest = json.loads((runtime / "manifest.json").read_text(encoding="utf-8"))
    interpreter = (runtime / manifest["python"]).resolve(strict=True)
    if not interpreter.is_relative_to(runtime.resolve()) or interpreter not in paths:
        raise RuntimeError("Packaged Python interpreter is not a native runtime binary")
    return paths


def sign_runtime(runtime: Path) -> None:
    """Sign every Mach-O executable/library before Tauri seals the app."""
    runtime = runtime.resolve(strict=True)
    paths = native_code(runtime)
    for path in paths:
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-",
                        "--timestamp=none", str(path)], check=True)
    print(f"Ad-hoc signed {len(paths)} native runtime files.")


def verify_app(app: Path) -> None:
    """Fail if the copied installer lacks an intact app or runtime signature."""
    app = app.resolve(strict=True)
    if not (app / "Contents/_CodeSignature/CodeResources").is_file():
        raise RuntimeError("Missing macOS application resource seal")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict",
                    "--verbose=2", str(app)], check=True)
    paths = native_code(app / "Contents/Resources/installer-runtime")
    # The runtime ships in Resources, not the conventional nested-code paths.
    # Verify those Mach-O signatures individually in addition to the app seal.
    for path in paths:
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(path)],
                       check=True)
    print(f"Verified macOS app resource seal and {len(paths)} native runtime signatures.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("sign-runtime", "verify-app"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("macOS code signing requires a macOS build host")
    if args.action == "sign-runtime":
        sign_runtime(args.path)
    else:
        verify_app(args.path)


if __name__ == "__main__":
    main()
