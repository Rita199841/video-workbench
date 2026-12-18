"""Pure FFmpeg deterministic scene boundary detection and black-frame pre-filtering."""

from __future__ import annotations

import re
from pathlib import Path

from .ffmpeg_tools import find_ffmpeg, run_command
from .schemas import ShotCandidate, VideoProbe

_PTS_TIME_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
_BLACK_RANGE_RE = re.compile(r"black_start:([0-9]+(?:\.[0-9]+)?)\s+black_end:([0-9]+(?:\.[0-9]+)?)")


def parse_scene_cut_ms(stderr: str, duration_ms: int) -> list[int]:
    """Extract sorted, unique cut timestamps (in ms) from FFmpeg showinfo stderr."""
    cuts: list[int] = []
    for match in _PTS_TIME_RE.finditer(stderr):
        ms = round(float(match.group(1)) * 1000)
        if 0 < ms < duration_ms:
            cuts.append(ms)
    return sorted(set(cuts))


def parse_black_intervals_ms(stderr: str, duration_ms: int) -> list[tuple[int, int]]:
    """Extract black intervals (start_ms, end_ms) from FFmpeg blackdetect stderr."""
    intervals: list[tuple[int, int]] = []
    for match in _BLACK_RANGE_RE.finditer(stderr):
        start_ms = max(0, round(float(match.group(1)) * 1000))
        end_ms = min(duration_ms, round(float(match.group(2)) * 1000))
        if end_ms > start_ms:
            intervals.append((start_ms, end_ms))
    return intervals


def _overlap_ratio(start_ms: int, end_ms: int, intervals: list[tuple[int, int]]) -> float:
    length = end_ms - start_ms
    if length <= 0 or not intervals:
        return 0.0
    covered = 0
    for b_start, b_end in intervals:
        lo = max(start_ms, b_start)
        hi = min(end_ms, b_end)
        if hi > lo:
            covered += hi - lo
    return min(1.0, round(covered / length, 4))


def _merge_short_boundaries(
    cuts_ms: list[int],
    duration_ms: int,
    *,
    min_shot_ms: int,
    max_shot_ms: int | None = None,
) -> list[tuple[int, int]]:
    """Convert raw cut timestamps into clean, monotonic [start_ms, end_ms] segments."""
    points = [0, *cuts_ms, duration_ms]
    raw_segments = [(points[i], points[i + 1]) for i in range(len(points) - 1)]
    raw_segments = [(s, e) for s, e in raw_segments if e > s]
    if not raw_segments:
        return [(0, duration_ms)]

    merged: list[tuple[int, int]] = []
    for start, end in raw_segments:
        if merged and (end - start) < min_shot_ms:
            prev_start, _ = merged[-1]
            merged[-1] = (prev_start, end)
        else:
            merged.append((start, end))

    # If the very first shot is shorter than min_shot_ms and there is a neighbor, fold forward.
    if len(merged) >= 2 and (merged[0][1] - merged[0][0]) < min_shot_ms:
        _, next_end = merged[1]
        merged[1] = (merged[0][0], next_end)
        merged.pop(0)

    if max_shot_ms and max_shot_ms >= min_shot_ms:
        chunked: list[tuple[int, int]] = []
        for start, end in merged:
            cursor = start
            while (end - cursor) > max_shot_ms:
                next_cut = cursor + max_shot_ms
                if (end - next_cut) < min_shot_ms:
                    break
                chunked.append((cursor, next_cut))
                cursor = next_cut
            chunked.append((cursor, end))
        merged = chunked

    return merged


def detect_shots(
    probe: VideoProbe,
    *,
    source_id: str,
    scene_threshold: float = 0.30,
    min_shot_ms: int = 600,
    max_shot_ms: int | None = None,
    detect_black: bool = True,
    black_ratio_threshold: float = 0.85,
    ffmpeg_bin: str | None = None,
) -> list[ShotCandidate]:
    """Detect exact camera cuts via FFmpeg scene filter and flag pure-black dead shots."""
    if not (0.05 <= scene_threshold <= 0.95):
        raise ValueError("scene_threshold 必须在 [0.05, 0.95] 区间内。")
    if min_shot_ms <= 0:
        raise ValueError("min_shot_ms 必须大于 0。")

    ffmpeg = ffmpeg_bin or find_ffmpeg()
    video_path = Path(probe.source_path)

    # Downscale internally inside the filtergraph when probing 4K for much faster scene detection.
    scale_prefix = "scale='min(640,iw)':-2," if max(probe.width, probe.height) > 640 else ""
    vf_parts = []
    if detect_black:
        vf_parts.append("blackdetect=d=0.25:pix_th=0.10")
    vf_parts.append(f"select='gt(scene,{scene_threshold:.3f})'")
    vf_parts.append("showinfo")
    vf = scale_prefix + ",".join(vf_parts)

    proc = run_command(
        [
            ffmpeg,
            "-nostdin",
            "-hide_banner",
            "-i",
            str(video_path),
            "-vf",
            vf,
            "-an",
            "-f",
            "null",
            "-",
        ],
        timeout=300.0,
    )

    cuts_ms = parse_scene_cut_ms(proc.stderr, probe.duration_ms)
    black_intervals = (
        parse_black_intervals_ms(proc.stderr, probe.duration_ms) if detect_black else []
    )
    segments = _merge_short_boundaries(
        cuts_ms,
        probe.duration_ms,
        min_shot_ms=min_shot_ms,
        max_shot_ms=max_shot_ms,
    )

    shots: list[ShotCandidate] = []
    for idx, (start_ms, end_ms) in enumerate(segments, start=1):
        ratio = _overlap_ratio(start_ms, end_ms, black_intervals)
        shots.append(
            ShotCandidate(
                shot_id=f"{source_id}-S{idx:02d}",
                shot_index=idx,
                start_ms=start_ms,
                end_ms=end_ms,
                duration_ms=end_ms - start_ms,
                is_black_filtered=ratio >= black_ratio_threshold,
                black_ratio=ratio,
            )
        )
    return shots
