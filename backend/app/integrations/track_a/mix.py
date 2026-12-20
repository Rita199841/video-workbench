"""Render confirmed Track A shots on one 30 fps timeline.

Adapt the single-picture cuts, 0.75x floor and portrait framing of v0.4.
Only caller-authorized private copies are inputs. A reference is never needed.
"""

import json
import math
import os
import subprocess
from array import array
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from app.core.config import get_settings
from app.integrations.audio_kit.bed_synth import generate_ugc_bed

FPS = 30
_LOCAL = ("-protocol_whitelist", "file")
_MOV = (*_LOCAL, "-f", "mov", "-threads", "2")
_FFMPEG = ("ffmpeg", "-nostdin", "-xerror", "-filter_threads", "2")
_OUTPUT = (
    "-map_metadata",
    "-1",
    "-map_chapters",
    "-1",
    "-movie_timescale",
    "30000",
    "-video_track_timescale",
    "30000",
)


@dataclass(frozen=True)
class Shot:
    source: Path
    start_ms: int
    duration_ms: int  # Usable duration remaining after the in-point.
    frames: int


def dimensions() -> tuple[int, int]:
    width = int(get_settings().mix_output_width)
    return width, width * 16 // 9


def _run(program: str, *args: str | Path) -> bytes:
    result = subprocess.run(
        [program, "-v", "error", "-max_alloc", "134217728", *args],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=600,
        env={"PATH": os.environ.get("PATH", os.defpath)},
    )
    return result.stdout


def _span(path: Path, stream: str) -> int:
    # A container can include an audio track longer than its picture, or vice versa.
    data = _run(
        "ffprobe",
        *_MOV,
        "-select_streams",
        stream,
        "-show_entries",
        "stream=duration,start_time",
        "-of",
        "json",
        path.absolute(),
    )
    tracks = json.loads(data)["streams"]
    if not tracks or not abs(float(tracks[0]["start_time"])) <= 0.001:
        raise ValueError("所需画面或原声音轨缺失或起始时间偏移。")
    return math.ceil(1000 * float(tracks[0]["duration"]))


def _check(path: Path, frames: int, voiced: bool = False) -> int:
    if not 0 < path.stat().st_size <= get_settings().output_bytes:
        raise ValueError("混剪文件为空或超过大小限制。")
    # Count decoded pictures, not the frame count advertised by the MP4 header.
    data = _run(
        "ffprobe",
        *_MOV,
        "-count_frames",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,pix_fmt,avg_frame_rate,nb_read_frames,"
        "duration,start_time",
        "-of",
        "json",
        path,
    )
    tracks = json.loads(data)["streams"]
    video = tracks[0]
    actual = int(video["nb_read_frames"])
    if (
        len(tracks) != (2 if voiced else 1)
        or video["codec_type"] != "video"
        or video["codec_name"] != "h264"
        or video["pix_fmt"] != "yuv420p"
        or (video["width"], video["height"]) != dimensions()
        or video["avg_frame_rate"] != f"{FPS}/1"
        or actual != frames
        or not all(
            abs(float(t["start_time"])) <= 0.001
            and abs(float(t["duration"]) - frames / FPS) <= 0.001
            for t in tracks
        )
    ):
        raise ValueError("混剪规格、时间轴或实测帧数与配片方案不符。")
    if voiced:
        if tracks[1]["codec_type"] != "audio" or tracks[1]["codec_name"] != "aac":
            raise ValueError("混剪音轨异常。")
        # Bounded to 300s of mono PCM. AAC padding does not count toward source coverage.
        pcm = _run(
            *_FFMPEG,
            *_MOV,
            "-i",
            path,
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "12000",
            "-t",
            f"{frames / FPS:.6f}",
            "-f",
            "s16le",
            "pipe:1",
        )
        samples = array("h", pcm)
        if len(samples) < frames * 400 - 12 or max(samples) - min(samples) < 64:
            raise ValueError("音轨静音或解码后时长不足。")
    return actual


def _cut(shot: Shot, path: Path) -> int:
    available = min(shot.duration_ms, _span(shot.source, "V:0") - shot.start_ms)
    if shot.start_ms < 0 or shot.frames < 1 or available < 25 * shot.frames:
        raise ValueError("入点非法或剩余画面不足以按最低 0.75 倍速混剪。")
    # Sample at 30-40 fps, then play the chosen frames at 30. Seek a little early
    # so a late in-point within the last source frame still has a picture.
    rate = max(FPS, shot.frames * 1000 / available)
    seek = max(0, shot.start_ms - 1000)
    offset = (shot.start_ms - seek) / 1000
    width, height = dimensions()
    filters = (
        f"fps={rate:.9f}:start_time={offset:.3f}:round=up:eof_action=pass,"
        f"settb=1/{FPS},setpts=N,"
        "crop='min(iw,ih*9/16/sar)':'min(ih,iw*16/9*sar)',"
        f"scale={width}:{height},setsar=1"
    )
    _run(
        *_FFMPEG,
        "-ss",
        f"{seek / 1000:.3f}",
        *_MOV,
        "-i",
        shot.source.absolute(),
        "-map",
        "0:V:0",
        "-an",
        "-vf",
        filters,
        "-r",
        str(FPS),
        "-frames:v",
        str(shot.frames),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-threads",
        "2",
        "-bf",
        "0",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        *_OUTPUT,
        "-fs",
        str(get_settings().output_bytes),
        path,
    )
    return _check(path, shot.frames)


def _assemble(
    directory: Path, parts: list[Path], frames: int, audio: Path | None, bed_seed: int | None
) -> Path:
    # Only generated filenames go into the concat manifest. No per-cut audio or AAC delays.
    manifest = directory / "cuts.txt"
    manifest.write_text("".join(f"file {part.name}\n" for part in parts), encoding="ascii")
    sound = []
    if bed_seed is not None:
        # Bound Python synthesis memory even for a five-minute mix. Only read local PCM.
        bed = generate_ugc_bed(directory / "bed.wav", duration_ms=12000, seed=bed_seed)
        sound = [
            *_LOCAL,
            "-stream_loop",
            "-1",
            "-f",
            "wav",
            "-i",
            bed,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-af",
            f"atrim=end_sample={frames * 1600},loudnorm=I=-20:TP=-2:LRA=7,"
            f"aresample=48000,apad,atrim=end_sample={frames * 1600},asetpts=N/SR/TB",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-ac",
            "2",
        ]
    elif audio is not None:
        if _span(audio, "a:0") * FPS < frames * 1000:
            raise ValueError("原声音轨短于混剪方案。")
        sound = [
            *_MOV,
            "-i",
            audio.absolute(),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-af",
            f"aresample=48000,atrim=end_sample={frames * 1600},asetpts=N/SR/TB",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-ac",
            "2",
        ]
    else:
        sound = ["-map", "0:v:0", "-an"]
    final = directory / "review.mp4"
    _run(
        *_FFMPEG,
        *_LOCAL,
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        manifest,
        *sound,
        "-c:v",
        "copy",
        "-movflags",
        "+faststart",
        *_OUTPUT,
        "-fs",
        str(get_settings().output_bytes),
        final,
    )
    _check(final, frames, voiced=audio is not None or bed_seed is not None)
    return final


def render(
    shots: list[Shot], output: Path, audio: Path | None = None, *, bed_seed: int | None = None
) -> list[int]:
    """Publish a new review file only after both shot and final checks pass."""
    frames = sum(shot.frames for shot in shots)
    if not (1 <= len(shots) <= 60 and 1 <= frames <= 300 * FPS) or output.exists():
        raise ValueError("请使用新的输出位置。最多 60 段、总长 300 秒。")
    try:
        with TemporaryDirectory(dir=output.absolute().parent) as temp:
            directory = Path(temp)
            parts = [directory / f"{i}.mp4" for i in range(len(shots))]
            counts = []
            size = 0
            for shot, part in zip(shots, parts, strict=True):
                counts.append(_cut(shot, part))
                size += part.stat().st_size
                if size > get_settings().output_bytes:
                    raise ValueError("混剪片段总大小超限。请缩短方案。")
            final = _assemble(directory, parts, frames, audio, bed_seed)
            os.link(final, output)
            return counts
    except (
        OSError,
        subprocess.SubprocessError,
        KeyError,
        IndexError,
        TypeError,
        OverflowError,
    ) as exc:
        raise ValueError("请检查 FFmpeg、素材可解码性、音轨与片段时长。") from exc
