"""Explicitly activated, bounded offline media tools; no user-controlled commands."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import random
import sys
import textwrap
import unicodedata
import wave

from app.tools.code_tools import _run_trusted_python

MAX_VIDEO_BYTES = 32 * 1024 * 1024
MAX_PROMPT_CHARS = 2000
_MAX_SECONDS = 45
_CLOUD_MODEL = "gemini-omni-1.2-flash"
_CLOUD_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"


class MediaToolError(ValueError):
    """Sanitized error; never includes a provider body or path."""


def cloud_configured() -> bool:
    return (
        os.getenv("AXON_MEDIA_VIDEO_MODEL", "").strip() == _CLOUD_MODEL
        and bool(os.getenv("GEMINI_API_KEY", "").strip())
    )


async def cloud_video(prompt: str, target: Path) -> None:
    """Single explicitly approved, fixed-origin request; no paid retries.

    Gemini Interactions API inline video response:
    https://aistudio.google.com/docs/omni. No URL downloads or redirects.
    """
    import httpx

    if not cloud_configured():
        raise MediaToolError("Cloud video provider is unavailable.")
    key = os.environ["GEMINI_API_KEY"].strip()
    try:
        async with asyncio.timeout(55):
            async with httpx.AsyncClient(timeout=httpx.Timeout(50.0, connect=8.0),
                                         follow_redirects=False, trust_env=False) as client:
                async with client.stream(
                    "POST", _CLOUD_URL,
                    headers={"x-goog-api-key": key},
                    json={"model": _CLOUD_MODEL, "input": prompt,
                          "response_format": {"type": "video", "duration": "5s",
                                              "resolution": "720p"}},
                ) as reply:
                    reply.raise_for_status()
                    # Limit bytes of decoded HTTP response before JSON parsing.
                    maximum = MAX_VIDEO_BYTES * 4 // 3 + 131072
                    body = bytearray()
                    async for chunk in reply.aiter_bytes():
                        if len(body) + len(chunk) > maximum:
                            raise MediaToolError("Cloud video exceeds the size cap.")
                        body.extend(chunk)
                result = json.loads(body)
                if result.get("status") != "completed":
                    raise MediaToolError("Cloud generation did not complete.")
                videos = [
                    item for step in result.get("steps", []) if step.get("type") == "model_output"
                    for item in step.get("content", []) if item.get("type") == "video"
                ]
                if len(videos) != 1 or videos[0].get("mime_type") != "video/mp4":
                    raise MediaToolError("Cloud video response is invalid.")
                data = base64.b64decode(videos[0]["data"], validate=True)
                if not 12 <= len(data) <= MAX_VIDEO_BYTES or data[4:8] != b"ftyp":
                    raise MediaToolError("Cloud output is not bounded MP4 media.")
                with target.open("xb") as output:
                    output.write(data)
    except asyncio.CancelledError:
        raise
    except Exception:
        raise MediaToolError("Cloud generation failed safely; local fallback is available.") from None


_FIXED_EXEC = """
import subprocess,sys
completed = subprocess.run(sys.argv[1:], stdin=subprocess.DEVNULL, shell=False)
raise SystemExit(completed.returncode)
"""


async def native(name: str, arguments: list[str], cwd: Path) -> str:
    """Launch only a trusted executable from PATH with fixed, internal arguments.

    Reuses Coder's bounded UTF-8 process-tree launcher, with no ambient secrets
    and Windows Job Object / POSIX group cleanup on timeout/cancellation.
    """
    # Ignore relative PATH and Windows' implicit current-directory search.
    allowed = {"ffmpeg", "ffprobe", "say", "powershell.exe"}
    if name not in allowed:
        raise MediaToolError("Unrecognized native media executable.")
    filename = name + ".exe" if os.name == "nt" and not name.endswith(".exe") else name
    executable = None
    for directory in os.get_exec_path():
        base = Path(directory)
        if not base.is_absolute():
            continue
        candidate = base / filename
        if candidate.is_file() and os.access(candidate, os.X_OK):
            resolved = candidate.resolve(strict=True)
            # Never execute programs from the runtime workspace.
            if not resolved.is_relative_to(cwd.parent.parent):
                executable = resolved
                break
    if executable is None:
        raise MediaToolError("Required media executable is unavailable.")
    try:
        result = await _run_trusted_python(
            Path(sys.executable).resolve(strict=True), _FIXED_EXEC,
            [str(executable), *arguments], cwd=cwd, timeout=60,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        raise MediaToolError("Native media processing failed safely.") from None
    if result.returncode:
        raise MediaToolError("Native media processing failed safely.")
    return result.stdout


def clean_prompt(prompt: str) -> str:
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS:
        raise MediaToolError("Media prompt must contain bounded text.")
    # Prevent control characters from injecting subtitle syntax or native data
    # structures. Text is never placed into command arguments or filter strings.
    value = "".join(" " if unicodedata.category(c).startswith("C") else c for c in prompt)
    return " ".join(value.split())[:240]


def _keyframes(directory: Path, text: str) -> None:
    # Deterministic abstract scene concept from the prompt; no model weights.
    from PIL import Image, ImageDraw

    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
    for i in range(2):
        rand = random.Random(seed + i)
        colors = [tuple(rand.randint(32, 145) for _ in range(3)) for _ in range(3)]
        image = Image.new("RGB", (960, 540), colors[0])
        draw = ImageDraw.Draw(image)
        for y in range(540):
            frac = y / 539
            color = tuple(int(a * (1 - frac) + b * frac) for a, b in zip(colors[0], colors[1]))
            draw.line((0, y, 959, y), fill=color)
        for j in range(10):
            x, y = rand.randrange(960), rand.randrange(540)
            radius = rand.randint(40, 140)
            draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                         outline=colors[2], width=4)
        # Native subtitle file carries actual text; this image is abstract art.
        draw.polygon([(190, 420), (440 + i * 70, 80), (730, 420)], fill=colors[1])
        with (directory / f"keyframe{i + 1:02}.png").open("xb") as file:
            image.save(file, format="PNG")


def _stamp(seconds: float) -> str:
    millis = round(seconds * 1000)
    hours, millis = divmod(millis, 3600000)
    minutes, millis = divmod(millis, 60000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


async def _speech(text: str, directory: Path) -> tuple[float, bool]:
    # On Unix prefer native FFmpeg flite. For scripts it cannot pronounce,
    # narrate an explicit fixed English line while keeping original captions.
    # macOS say/Windows SAPI use the installed system voice (language coverage
    # depends on installed voice packs). No model or voice downloads are made.
    non_ascii = not text.isascii()
    if sys.platform == "darwin":
        speech = text
        (directory / "speech.txt").write_text(speech, encoding="utf-8")
        await native("say", ["-f", "speech.txt", "-o", "narration.aiff"], directory)
        source = "narration.aiff"
        non_ascii = False
    elif os.name == "nt":
        (directory / "speech.txt").write_text(text, encoding="utf-8")
        # Fixed PowerShell script; prompt read as data from a generated file.
        script = (
            "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.SetOutputToWaveFile([IO.Path]::GetFullPath('narration.wav'));"
            "try {$s.Speak([IO.File]::ReadAllText([IO.Path]::GetFullPath('speech.txt'),"
            "[Text.Encoding]::UTF8))} finally {$s.Dispose()}"
        )
        await native("powershell.exe", ["-NoProfile", "-NonInteractive", "-EncodedCommand",
                                       base64.b64encode(script.encode("utf-16-le")).decode()], directory)
        source = "narration.wav"
        non_ascii = False
    else:
        speech = "Visual concept. Read the original caption on screen." if non_ascii else text
        (directory / "speech.txt").write_text(speech, encoding="utf-8")
        await native("ffmpeg", ["-nostdin", "-v", "error", "-n", "-f", "lavfi",
                               "-i", "flite=textfile=speech.txt:voice=slt",
                               "-t", str(_MAX_SECONDS), "narration.wav"], directory)
        source = "narration.wav"
    await native("ffmpeg", ["-nostdin", "-v", "error", "-n", "-i", source,
                           "-t", str(_MAX_SECONDS), "-ac", "1", "-ar", "22050",
                           "-c:a", "pcm_s16le", "audio.wav"], directory)
    try:
        with wave.open(str(directory / "audio.wav"), "rb") as audio:
            duration = audio.getnframes() / audio.getframerate()
            if not 0.15 <= duration <= _MAX_SECONDS:
                raise MediaToolError("Local narration was invalid.")
    except (OSError, wave.Error, EOFError):
        raise MediaToolError("Local narration was invalid.") from None
    return duration, non_ascii


async def validate_video(directory: Path, filename: str) -> None:
    target = directory / filename
    if target.is_symlink() or not target.is_file() or not 12 <= target.stat().st_size <= MAX_VIDEO_BYTES:
        raise MediaToolError("Video exceeds the output cap.")
    # Probe bounded metadata only, never permit nested file/network protocols.
    raw = await native("ffprobe", ["-v", "error", "-protocol_whitelist", "file",
                                  "-show_entries", "stream=codec_type,codec_name,width,height:format=duration",
                                  "-of", "json", filename], directory)
    try:
        meta = json.loads(raw)
        streams = meta["streams"]
        if not any(s["codec_type"] == "video" and s["codec_name"] == "h264" and
                   0 < s["width"] <= 1920 and 0 < s["height"] <= 1080 for s in streams):
            raise MediaToolError("Media is not a supported H.264 video.")
        if not 0 < float(meta["format"]["duration"]) <= 60:
            raise MediaToolError("Media duration exceeds the bound.")
    except (KeyError, TypeError, ValueError):
        raise MediaToolError("Media output could not be validated.") from None


async def local_video(prompt: str, directory: Path) -> bool:
    """Render abstract keyframes, local speech and UTF-8 captions to MP4."""
    text = clean_prompt(prompt)
    _keyframes(directory, text)
    duration, substituted = await _speech(text, directory)
    duration = max(3.0, duration)
    # SRT with bounded literal captions; braces/backslash stripped so libass
    # cannot interpret user text as formatting. Use separate subtitle artifact.
    caption = text.replace("{", "(").replace("}", ")").replace("\\", "/").replace("<", "(").replace(">", ")")
    if len(" ".join(prompt.split())) > 240:
        caption += "…"
    chunks = textwrap.wrap(caption, width=44, break_long_words=True) or ["Visual concept"]
    groups = ["\n".join(chunks[i:i + 2]) for i in range(0, len(chunks), 2)]
    duration = min(_MAX_SECONDS, max(duration, len(groups) * 2.0))
    gap = duration / len(groups)
    srt = "\n".join(f"{i + 1}\n{_stamp(i * gap)} --> {_stamp((i + 1) * gap)}\n{line}\n"
                    for i, line in enumerate(groups))
    (directory / "captions.srt").write_text(srt, encoding="utf-8")
    frames = math.ceil(duration * 24 / 2)
    zoom = (
        "scale=1280:-1,zoompan=z='min(zoom+0.0015,1.20)':x='iw/2-iw/zoom/2':"
        f"y='ih/2-ih/zoom/2':d={frames}:s=640x360:fps=24,setsar=1"
    )
    filtergraph = (
        f"[0:v]{zoom}[first];[1:v]{zoom}[second];"
        "[first][second]concat=n=2:v=1:a=0,subtitles=filename=captions.srt[v]"
    )
    await native("ffmpeg", [
        "-nostdin", "-v", "error", "-n", "-i", "keyframe01.png", "-i", "keyframe02.png",
        "-i", "audio.wav", "-filter_complex_threads", "1", "-filter_complex", filtergraph,
        "-map", "[v]", "-map", "2:a", "-af", "apad", "-t", f"{duration:.3f}",
        "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-movflags", "+faststart", "-fs", str(MAX_VIDEO_BYTES), "video.mp4",
    ], directory)
    await validate_video(directory, "video.mp4")
    for name in ("speech.txt", "narration.wav", "narration.aiff", "audio.wav"):
        (directory / name).unlink(missing_ok=True)
    return substituted
