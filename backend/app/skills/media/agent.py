"""Trusted Phase 5 media execution boundary; approval is graph-owned."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import stat
from uuid import UUID, uuid4
from weakref import WeakKeyDictionary

from app.security.paths import resolve_workspace_path

from .tools import (
    MediaToolError, clean_prompt, cloud_configured, cloud_video, local_video,
    validate_video,
)

# Per event loop: one generation at once, without cross-loop asyncio binding.
_SEMAPHORES = WeakKeyDictionary()


def _semaphore():
    loop = asyncio.get_running_loop()
    if loop not in _SEMAPHORES:
        _SEMAPHORES[loop] = asyncio.Semaphore(1)
    return _SEMAPHORES[loop]


def _output_dir(workspace: Path) -> Path:
    root = workspace.resolve(strict=True)
    parent = root / "media_outputs"
    parent.mkdir(mode=0o700, exist_ok=True)
    st = parent.lstat()
    if (stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode)
            or bool(getattr(st, "st_file_attributes", 0) & 0x400)
            or resolve_workspace_path(root, "media_outputs") != parent):
        raise MediaToolError("Unsafe media output directory.")
    output = parent / str(uuid4())
    output.mkdir(mode=0o700)
    return output


async def generate_media(
    workspace_root: Path, *, thread_id: str, prompt: str, cloud_allowed: bool,
) -> list[dict]:
    """Generate only fresh, relative artifacts; no external paths or attachments.

    Caller MUST hold persisted one-use HITL authorization before passing
    cloud_allowed=True. This trusted internal entry is not a public tool.
    """
    if os.environ.get("AXON_MEDIA_ENABLED", "").strip().lower() != "true":
        raise MediaToolError("Media skill is disabled.")
    try:
        if str(UUID(thread_id)) != thread_id or type(cloud_allowed) is not bool:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise MediaToolError("Invalid media request.") from None
    clean_prompt(prompt)
    async with _semaphore():
        directory = _output_dir(workspace_root)
        cloud_target = directory / "cloud.mp4"
        root = workspace_root.resolve(strict=True)

        def artifact(kind: str, filename: str, description: str) -> dict:
            relative = (directory / filename).relative_to(root).as_posix()
            if resolve_workspace_path(root, relative, require_exists=True) != directory / filename:
                raise MediaToolError("Invalid output reference.")
            return {"type": kind, "rel_path": relative, "description": description}

        try:
            if cloud_allowed and cloud_configured():
                try:
                    await cloud_video(prompt, cloud_target)
                    await validate_video(directory, "cloud.mp4")
                    return [artifact("video", "cloud.mp4", "Approved cloud-generated video.")]
                except MediaToolError:
                    cloud_target.unlink(missing_ok=True)
            substituted = await local_video(prompt, directory)
            return [
                artifact("image", "keyframe01.png", "Local procedural concept keyframe 1."),
                artifact("image", "keyframe02.png", "Local procedural concept keyframe 2."),
                artifact("video", "video.mp4", "Local narrated Ken Burns concept video."
                         + (" English narration; original caption preserved." if substituted else "")),
                artifact("text", "captions.srt", "Local subtitle file."),
            ]
        except BaseException:
            # All generated data belongs to a unique service-created directory.
            # Do not retain partially rendered output or failed provider bodies.
            shutil.rmtree(directory, ignore_errors=True)
            raise


async def run(state: dict, prompt: str) -> dict:
    """Registry entry cannot execute paid or filesystem effects directly."""
    raise MediaToolError("Media generation requires the graph's explicit execution boundary.")
