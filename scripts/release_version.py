"""Deterministically bump Axon's committed stable SemVer metadata.

This tool does not create commits, tags, or releases and never operates on the
runtime workspace. The publishing gate independently checks *remote* stable
versions/tags; local tag inspection is only an additional preflight safeguard.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib

from prepare_signed_updater import release_version

ROOT = Path(__file__).resolve().parents[1]
FILES = ("package.json", "package-lock.json", "src-tauri/Cargo.toml", "src-tauri/tauri.conf.json")
STABLE = re.compile(r"(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})")
# Windows NSIS file-version components must fit in 16 bits.
MAX_COMPONENT = 65_535


def parse_version(value: str) -> tuple[int, int, int]:
    if not isinstance(value, str) or not STABLE.fullmatch(value):
        raise ValueError("Expected a stable X.Y.Z version")
    parts = tuple(map(int, value.split(".")))
    if any(part > MAX_COMPONENT for part in parts):
        raise ValueError("Version components must fit Windows NSIS (0-65535)")
    return parts


def checked_version(root: Path = ROOT) -> str:
    version = release_version(root)
    parse_version(version)
    return version


def next_version(current: str, part: str = "patch") -> str:
    parts = list(parse_version(current))
    try:
        index = ("major", "minor", "patch").index(part)
    except ValueError:
        raise ValueError("Expected major, minor, or patch") from None
    parts[index] += 1
    parts[index + 1:] = [0] * (2 - index)
    result = ".".join(map(str, parts))
    parse_version(result)
    return result


def _json(text: str):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON metadata key: {key}")
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=unique)


def _replace_once(text: str, pattern: str, new: str) -> str:
    changed, count = re.subn(pattern, lambda match: match[1] + new + match[2], text, flags=re.MULTILINE)
    if count != 1:
        raise ValueError("Version metadata formatting is ambiguous; no files were changed")
    return changed


def _rewrite(name: str, text: str, old: str, new: str) -> str:
    """Replace only the designated version values, preserving other bytes."""
    old_regex = re.escape(old)
    if name.endswith("Cargo.toml"):
        before = tomllib.loads(text)
        # Do not accidentally rewrite dependency versions in a later table.
        header = re.search(r"^\[package\][ \t]*\r?$", text, flags=re.MULTILINE)
        if header is None:
            raise ValueError("Expected a Cargo package table")
        tail = text[header.end():]
        next_table = re.search(r"^\[", tail, flags=re.MULTILINE)
        end = header.end() + (next_table.start() if next_table else len(tail))
        body = text[header.end():end]
        body = _replace_once(body, rf'^(version[ \t]*=[ \t]*"){old_regex}(")', new)
        changed = text[:header.end()] + body + text[end:]
        before["package"]["version"] = new
        if tomllib.loads(changed) != before:
            raise ValueError("Unexpected Cargo metadata change")
        return changed
    before = _json(text)
    changed = _replace_once(text, rf'^(  "version"[ \t]*:[ \t]*"){old_regex}(")', new)
    before["version"] = new
    if name == "package-lock.json":
        # npm's root package is packages[""]; dependent package versions are
        # untouched even when a dependency happens to share Axon's version.
        root_entry = re.search(r'^    ""[ \t]*:[ \t]*\{\r?$', changed, flags=re.MULTILINE)
        if root_entry is None:
            raise ValueError("Expected npm's root package lock entry")
        end = re.search(r'^    \}', changed[root_entry.end():], flags=re.MULTILINE)
        if end is None:
            raise ValueError("Unterminated npm root package lock entry")
        stop = root_entry.end() + end.start()
        body = _replace_once(changed[root_entry.end():stop],
                             rf'^(      "version"[ \t]*:[ \t]*"){old_regex}(")', new)
        changed = changed[:root_entry.end()] + body + changed[stop:]
        before["packages"][""]["version"] = new
    if _json(changed) != before:
        raise ValueError("Unexpected JSON metadata change")
    return changed


def _check_local_tag(root: Path, version: str) -> None:
    result = subprocess.run(["git", "-C", str(root), "tag", "--list", "v*"],
                            check=True, capture_output=True, text=True, timeout=15)
    for tag in result.stdout.splitlines():
        if tag == f"v{version}":
            raise ValueError(f"Stable tag v{version} already exists locally; never reuse a tag")
        # Preview tags and unrelated tag names do not reserve stable versions.
        if re.fullmatch(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag):
            if parse_version(tag[1:]) > parse_version(version):
                raise ValueError("New stable version is older than an existing local stable tag")


def _safe_file(root: Path, name: str) -> Path:
    path = root / name
    if path.is_symlink() or path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Expected regular repository metadata file: {name}")
    return path


def _atomic_write(path: Path, data: bytes) -> None:
    # Stage in the same directory so replace is atomic on supported platforms.
    fd, temp = tempfile.mkstemp(prefix=f".{path.name}.version-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.chmod(temp, path.stat().st_mode)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def bump(root: Path, target: str) -> str:
    root = root.resolve(strict=True)
    paths = {name: _safe_file(root, name) for name in FILES}
    old = checked_version(root)
    if parse_version(target) <= parse_version(old):
        raise ValueError("New stable version must be greater than the current version")
    _check_local_tag(root, target)
    originals = {name: path.read_bytes() for name, path in paths.items()}
    # Complete all validation before modifying any file.
    changes = {name: _rewrite(name, raw.decode("utf-8"), old, target).encode("utf-8")
               for name, raw in originals.items()}
    written = []
    try:
        for name, path in paths.items():
            if path.read_bytes() != originals[name]:
                raise RuntimeError(f"Version metadata changed concurrently: {name}")
            _atomic_write(path, changes[name])
            written.append(name)
        if checked_version(root) != target:
            raise RuntimeError("Version metadata failed final synchronization check")
    except BaseException:
        for name in reversed(written):
            # Never overwrite a concurrent writer's modifications.
            if paths[name].read_bytes() == changes[name]:
                _atomic_write(paths[name], originals[name])
        raise
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("check", help="print the synchronized version")
    next_parser = actions.add_parser("next", help="print a deterministic successor, without changing files")
    next_parser.add_argument("--part", choices=("major", "minor", "patch"), default="patch")
    bump_parser = actions.add_parser("bump", help="explicitly update the four committed version files")
    choice = bump_parser.add_mutually_exclusive_group()
    choice.add_argument("--part", choices=("major", "minor", "patch"))
    choice.add_argument("--to")
    args = parser.parse_args()
    try:
        current = checked_version()
        if args.action == "check":
            print(current)
        elif args.action == "next":
            print(next_version(current, args.part))
        else:
            print(bump(ROOT, args.to if args.to is not None else next_version(current, args.part or "patch")))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Version change refused: {error}\n")


if __name__ == "__main__":
    main()
