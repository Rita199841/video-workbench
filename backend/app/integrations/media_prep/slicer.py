"""Frame-accurate shot slicing from the original 1080p-4K source video."""

from __future__ import annotations

from pathlib import Path

from .ffmpeg_tools import find_ffmpeg, run_command
from .schemas import ShotCandidate, VideoProbe


def slice_shots(
    probe: VideoProbe,
    shots: list[ShotCandidate],
    out_dir: Path,
    *,
    skip_black_filtered: bool = True,
    copy_streams: bool = False,
    crf: int = 18,
    ffmpeg_bin: str | None = None,
) -> list[ShotCandidate]:
    """Slice confirmed shots from the original high-res source (never the 720p proxy).

    Defaults to frame-accurate H.264 + AAC 48kHz re-encode matching video-workbench specs,
    preventing flash frames at cut points.
    """
    ffmpeg = ffmpeg_bin or find_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)

    updated: list[ShotCandidate] = []
    for shot in shots:
        if skip_black_filtered and shot.is_black_filtered:
            updated.append(shot)
            continue

        out_mp4 = out_dir / f"{shot.shot_id}.mp4"
        start_s = shot.start_ms / 1000.0
        duration_s = shot.duration_ms / 1000.0

        if copy_streams:
            cmd = [
                ffmpeg,
                "-nostdin",
                "-y",
                "-ss",
                f"{start_s:.3f}",
                "-i",
                probe.source_path,
                "-t",
                f"{duration_s:.3f}",
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(out_mp4),
            ]
        else:
            cmd = [
                ffmpeg,
                "-nostdin",
                "-y",
                "-ss",
                f"{start_s:.3f}",
                "-i",
                probe.source_path,
                "-t",
                f"{duration_s:.3f}",
                "-map",
                "0:v:0",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                str(crf),
                "-pix_fmt",
                "yuv420p",
            ]
            if probe.has_audio:
                cmd.extend(
                    ["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
                )
            else:
                cmd.append("-an")
            cmd.extend(["-movflags", "+faststart", str(out_mp4)])

        run_command(cmd, timeout=300.0)
        updated.append(shot.model_copy(update={"sliced_path": str(out_mp4.resolve())}))
    return updated
