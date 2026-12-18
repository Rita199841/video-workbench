"""Streaming SHA-256 and FFprobe metadata extraction for 1080p-4K source videos."""

from __future__ import annotations

import hashlib
import json
import math
from fractions import Fraction
from pathlib import Path

from .ffmpeg_tools import find_ffprobe, run_command
from .schemas import VideoProbe

_HASH_CHUNK_BYTES = 64 * 1024


def sha256_file(path: Path) -> str:
    """Compute SHA-256 incrementally without loading large 4K files into RAM."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_fps(stream: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = stream.get(key)
        if not raw or raw in ("0/0", "N/A"):
            continue
        try:
            value = float(Fraction(raw))
        except (ValueError, ZeroDivisionError):
            continue
        if value > 0 and math.isfinite(value):
            return round(value, 3)
    return 30.0


def probe_video(video_path: Path, *, ffprobe_bin: str | None = None) -> VideoProbe:
    """Probe resolution, FPS, duration, audio presence and streaming hash of a video."""
    resolved = video_path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"视频文件不存在:{resolved}")

    ffprobe = ffprobe_bin or find_ffprobe()
    proc = run_command(
        [
            ffprobe,
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            *(["-f", "mov"] if resolved.suffix.lower() == ".mp4" else []),
            "-show_entries",
            "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate,duration",
            "-of",
            "json",
            str(resolved),
        ],
        timeout=30.0,
    )
    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise ValueError(f"未检测到视频轨:{resolved}")

    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    raw_duration = fmt.get("duration") or video_stream.get("duration")
    if raw_duration is None:
        raise ValueError(f"无法读取视频时长:{resolved}")
    duration_seconds = float(raw_duration)
    if not (duration_seconds > 0 and math.isfinite(duration_seconds)):
        raise ValueError(f"视频时长非法:{duration_seconds}")

    width = int(video_stream["width"])
    height = int(video_stream["height"])
    size_bytes = resolved.stat().st_size
    sample_rate = (
        int(audio_stream["sample_rate"])
        if audio_stream and audio_stream.get("sample_rate")
        else None
    )

    return VideoProbe(
        source_path=str(resolved),
        size_bytes=size_bytes,
        sha256=sha256_file(resolved),
        width=width,
        height=height,
        fps=_parse_fps(video_stream),
        duration_ms=max(1, round(duration_seconds * 1000)),
        video_codec=str(video_stream.get("codec_name") or "unknown"),
        has_audio=audio_stream is not None,
        audio_codec=str(audio_stream.get("codec_name")) if audio_stream else None,
        audio_sample_rate=sample_rate,
        is_4k=max(width, height) >= 3840 or (width * height) >= (3840 * 2160),
    )
