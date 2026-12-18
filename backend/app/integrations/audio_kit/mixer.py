"""FFmpeg audio probing, non-silence QC, sidechain ducking mixer, and EBU R128 loudnorm."""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.integrations.media_prep.ffmpeg_tools import find_ffmpeg, find_ffprobe, run_command

from .schemas import AudioProbe

_MEAN_VOL_RE = re.compile(r"mean_volume:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dB")
_MAX_VOL_RE = re.compile(r"max_volume:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dB")


def probe_audio(
    audio_path: Path,
    *,
    silence_threshold_db: float = -65.0,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> AudioProbe:
    """Probe exact duration/sample-rate/channels and run FFmpeg volumedetect non-silence QC."""
    resolved = audio_path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"音频文件不存在:{resolved}")

    ffprobe = ffprobe_bin or find_ffprobe()
    proc = run_command(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "format=duration:stream=codec_name,sample_rate,channels,duration",
            "-of",
            "json",
            str(resolved),
        ],
        timeout=30.0,
    )
    info = json.loads(proc.stdout)
    streams = info.get("streams") or []
    if not streams:
        raise ValueError(f"未检测到音轨:{resolved}")
    stream = streams[0]
    raw_dur = info.get("format", {}).get("duration") or stream.get("duration")
    if raw_dur is None:
        raise ValueError(f"无法读取音频时长:{resolved}")
    duration_ms = max(1, round(float(raw_dur) * 1000))

    ffmpeg = ffmpeg_bin or find_ffmpeg()
    vol_proc = run_command(
        [
            ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-i",
            str(resolved),
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        timeout=60.0,
    )
    mean_match = _MEAN_VOL_RE.search(vol_proc.stderr)
    max_match = _MAX_VOL_RE.search(vol_proc.stderr)
    mean_db = float(mean_match.group(1)) if mean_match else None
    max_db = float(max_match.group(1)) if max_match else None
    is_silent = mean_db is None or mean_db <= silence_threshold_db

    return AudioProbe(
        path=str(resolved),
        duration_ms=duration_ms,
        sample_rate=int(stream.get("sample_rate") or 48000),
        channels=int(stream.get("channels") or 1),
        codec=str(stream.get("codec_name") or "unknown"),
        mean_volume_db=mean_db,
        max_volume_db=max_db,
        is_effectively_silent=is_silent,
    )


def mix_voice_with_bed(
    voice_path: Path,
    bed_path: Path,
    out_path: Path,
    *,
    music_volume: float = 0.14,
    ducking_enabled: bool = True,
    target_lufs: float = -16.0,
    sample_rate: int = 48000,
    channels: int = 2,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> AudioProbe:
    """Mix voiceover with background bed using sidechain ducking + EBU R128 loudness norm.

    Guarantees output duration matches voice_path (looping bed if shorter, trimming to voice)
    and outputs broadcast-ready 48kHz PCM WAV verified non-silent.
    """
    if not (0.0 <= music_volume <= 1.0):
        raise ValueError("music_volume 必须在 [0.0, 1.0] 范围内。")

    voice_resolved = voice_path.expanduser().resolve()
    bed_resolved = bed_path.expanduser().resolve()
    voice_info = probe_audio(voice_resolved, ffmpeg_bin=ffmpeg_bin, ffprobe_bin=ffprobe_bin)

    ffmpeg = ffmpeg_bin or find_ffmpeg()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cl = "stereo" if channels == 2 else "mono"
    target_samples = round((voice_info.duration_ms / 1000.0) * sample_rate)
    tail_norm = (
        f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=9,"
        f"aresample={sample_rate},asetpts=PTS-STARTPTS,"
        f"apad=whole_len={target_samples},"
        f"atrim=end_sample={target_samples},asetpts=PTS-STARTPTS[out]"
    )

    if ducking_enabled and music_volume > 0:
        filter_graph = (
            f"[0:a]aresample={sample_rate},aformat=channel_layouts={cl},"
            "acompressor=threshold=-18dB:ratio=3:attack=10:release=150,asplit=2[voice][sc];"
            f"[1:a]aresample={sample_rate},aformat=channel_layouts={cl},"
            f"volume={music_volume:.4f}[bed_raw];"
            "[bed_raw][sc]sidechaincompress=threshold=0.03:ratio=6:attack=25:release=250[bed];"
            f"[voice][bed]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,{tail_norm}"
        )
    else:
        filter_graph = (
            f"[0:a]aresample={sample_rate},aformat=channel_layouts={cl},"
            "acompressor=threshold=-18dB:ratio=3:attack=10:release=150[voice];"
            f"[1:a]aresample={sample_rate},aformat=channel_layouts={cl},"
            f"volume={music_volume:.4f}[bed];"
            f"[voice][bed]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,{tail_norm}"
        )

    run_command(
        [
            ffmpeg,
            "-nostdin",
            "-y",
            "-i",
            str(voice_resolved),
            "-stream_loop",
            "-1",
            "-i",
            str(bed_resolved),
            "-filter_complex",
            filter_graph,
            "-map",
            "[out]",
            "-c:a",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            str(out_path),
        ],
        timeout=180.0,
    )
    mixed_probe = probe_audio(out_path, ffmpeg_bin=ffmpeg_bin, ffprobe_bin=ffprobe_bin)
    if mixed_probe.is_effectively_silent:
        raise RuntimeError(f"混音产物检测为静音(mean_volume={mixed_probe.mean_volume_db} dB)。")
    return mixed_probe
