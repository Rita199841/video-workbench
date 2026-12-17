"""720p proxy (Astra <=512 MiB & Web preview), midpoint thumbnails, and contact sheets."""

from __future__ import annotations

import math
from pathlib import Path

from .ffmpeg_tools import find_ffmpeg, run_command
from .probe import probe_video
from .schemas import ProxyArtifact, ShotCandidate, VideoProbe

# GPT-6.3 Astra direct file upload limit is 512 MiB; keep safety margin at 450 MiB.
ASTRA_MAX_BYTES = 512 * 1024 * 1024
DEFAULT_PROXY_TARGET_MB = 450


def build_proxy(
    probe: VideoProbe,
    output_path: Path,
    *,
    max_long_edge: int = 1280,
    target_max_mb: int = DEFAULT_PROXY_TARGET_MB,
    crf: int = 26,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> ProxyArtifact:
    """Transcode a fast-start 720p proxy MP4 bounded below GPT-6.3 Astra's 512 MiB limit."""
    ffmpeg = ffmpeg_bin or find_ffmpeg()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if output_path.resolve() == Path(probe.source_path).resolve() or (
        output_path.exists() and output_path.samefile(probe.source_path)
    ):
        raise ValueError("A proxy cannot overwrite the source")
    # Decide orientation after FFmpeg autorotation. Fit inside 1280x720 or 720x1280.
    short_edge = min(720, max_long_edge)
    scale_filter = (
        f"scale=w='min(iw,if(gte(iw,ih),{max_long_edge},{short_edge}))':"
        f"h='min(ih,if(gte(iw,ih),{short_edge},{max_long_edge}))':"
        "force_original_aspect_ratio=decrease:force_divisible_by=2"
    )

    duration_s = max(1.0, probe.duration_ms / 1000.0)
    max_bytes = target_max_mb * 1024 * 1024
    # Cap video bitrate conservatively if the clip is long enough to risk exceeding max_bytes.
    audio_kbps = 96 if probe.has_audio else 0
    max_total_kbps = int((max_bytes * 8) / (duration_s * 1000) * 0.90)
    max_video_kbps = max(250, min(2800, max_total_kbps - audio_kbps))

    cmd = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-y",
        "-protocol_whitelist",
        "file",
        *(["-f", "mov"] if Path(probe.source_path).suffix.lower() == ".mp4" else []),
        "-i",
        probe.source_path,
        "-map",
        "0:V:0",
        "-vf",
        scale_filter,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        str(crf),
        "-maxrate",
        f"{max_video_kbps}k",
        "-bufsize",
        f"{max_video_kbps * 2}k",
        "-pix_fmt",
        "yuv420p",
    ]
    if probe.has_audio:
        cmd.extend(["-map", "0:a:0", "-c:a", "aac", "-b:a", f"{audio_kbps}k", "-ar", "48000"])
    else:
        cmd.append("-an")
    cmd.extend(["-movflags", "+faststart", str(output_path)])

    run_command(cmd, timeout=600.0)
    proxy_probe = probe_video(output_path, ffprobe_bin=ffprobe_bin)
    return ProxyArtifact(
        proxy_path=str(output_path.resolve()),
        width=proxy_probe.width,
        height=proxy_probe.height,
        size_bytes=proxy_probe.size_bytes,
        duration_ms=proxy_probe.duration_ms,
        within_astra_limit=proxy_probe.size_bytes <= ASTRA_MAX_BYTES,
    )


def extract_shot_thumbnails(
    video_path: Path,
    shots: list[ShotCandidate],
    thumb_dir: Path,
    *,
    thumb_max_edge: int = 640,
    ffmpeg_bin: str | None = None,
) -> list[ShotCandidate]:
    """Extract one representative midpoint JPEG frame per shot using pure FFmpeg."""
    ffmpeg = ffmpeg_bin or find_ffmpeg()
    thumb_dir.mkdir(parents=True, exist_ok=True)

    updated: list[ShotCandidate] = []
    for shot in shots:
        midpoint_s = ((shot.start_ms + shot.end_ms) / 2.0) / 1000.0
        out_jpg = thumb_dir / f"{shot.shot_id}.jpg"
        run_command(
            [
                ffmpeg,
                "-nostdin",
                "-y",
                "-ss",
                f"{midpoint_s:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                f"scale='min({thumb_max_edge},iw)':-2",
                "-q:v",
                "3",
                str(out_jpg),
            ],
            timeout=60.0,
        )
        updated.append(shot.model_copy(update={"thumbnail_path": str(out_jpg.resolve())}))
    return updated


def build_contact_sheet(
    shots: list[ShotCandidate],
    output_path: Path,
    *,
    columns: int = 4,
    tile_width: int = 320,
    ffmpeg_bin: str | None = None,
) -> Path | None:
    """Stitch shot thumbnails into a single review contact sheet using FFmpeg concat+tile."""
    thumbs = [
        Path(s.thumbnail_path)
        for s in shots
        if s.thumbnail_path and Path(s.thumbnail_path).is_file()
    ]
    if not thumbs:
        return None

    ffmpeg = ffmpeg_bin or find_ffmpeg()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cols = max(1, min(columns, len(thumbs)))
    rows = math.ceil(len(thumbs) / cols)

    list_file = output_path.with_suffix(".concat.txt")
    escaped_quote = "'\\''"
    lines = [f"file '{str(p).replace(chr(39), escaped_quote)}'" for p in thumbs]
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        run_command(
            [
                ffmpeg,
                "-nostdin",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-vf",
                f"scale={tile_width}:{tile_width}:force_original_aspect_ratio=decrease,"
                f"pad={tile_width}:{tile_width}:(ow-iw)/2:(oh-ih)/2:color=0x1e1e1e,"
                f"tile={cols}x{rows}:padding=8:margin=8:color=0x111111",
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(output_path),
            ],
            timeout=60.0,
        )
    finally:
        list_file.unlink(missing_ok=True)
    return output_path.resolve()
