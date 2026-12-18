"""Offline single-shot reframing. Only the subject detector uses machine learning."""

import json
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from app.integrations.hypit import FPS, _run

_SALIENCY = Path(__file__).with_name("shot_saliency.swift")
_ACTIONS = {
    "推近": r"推近|推进|拉近|pushin|zoomin",
    "特写": r"特写|突出|聚焦|放大|重新构图|智能构图|close-?up|focuson",
    "暖色": r"暖色调|暖色|暖|warmer|warm",
    "冷色": r"冷色调|冷色|冷|cooler|cool",
    "提亮": r"调亮|提亮|增亮|提高亮度|增加亮度|亮(?!度)|brighten|brighter",
    "压暗": r"调暗|压暗|降低亮度|暗|darken|darker",
}
_TONES = {
    "暖色": "colorbalance=rm=.085:bm=-.07:rh=.025:bh=-.025:pl=1",
    "冷色": "colorbalance=rm=-.07:bm=.085:rh=-.025:bh=.025:pl=1",
    "提亮": "eq=gamma=1.16",
    "压暗": "eq=gamma=0.86",
}


def vision_ready() -> bool:
    return sys.platform == "darwin" and _SALIENCY.is_file() and bool(shutil.which("swift"))


def instructions(feedback: str) -> list[str]:
    # Consume the whole request. Never silently apply just the supported half of a prompt.
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", feedback).casefold())
    actions = []
    for label, pattern in _ACTIONS.items():
        text, count = re.subn(pattern, "", text)
        if count:
            actions.append(label)
    rest = re.sub(
        r"请|把|让|将|稍微|稍|缓慢|慢慢|缓缓|智能|镜头|主体|产品|商品|画面|色调|一些|一点|"
        r"更|偏|调|到|并且|并|再|和|的|slowly|onthe|ofthe|the|subject|product|and|please|"
        r"alittle|slightly|image|picture|make|[,.、。+]",
        "",
        text,
    )
    if (
        rest
        or not actions
        or any(
            a in actions and b in actions
            for a, b in (("推近", "特写"), ("冷色", "暖色"), ("压暗", "提亮"))
        )
    ):
        raise ValueError("支持推近、特写、调暖、调冷、调亮或调暗。暂不支持换物或重绘。")
    return actions


def _focus(work: Path, inputs: tuple[str, ...], frames: int) -> tuple[float, float] | None:
    if not vision_ready():
        return None
    # Only three silent, downscaled frames from the shot window enter Vision.
    try:
        _run(
            work,
            *inputs,
            "-vf",
            f"fps={FPS},trim=end_frame={frames},fps={3 * FPS}/{frames}," + _cover(270, 480),
            "-frames:v",
            "3",
            "sample-%d.jpg",
            timeout=25,
        )
        images = sorted(work.glob("sample-*.jpg"))
        if len(images) != 3:
            return None
        output = _run(work, "swift", str(_SALIENCY), *map(str, images), timeout=60)
        points = [tuple(map(float, line.split())) for line in output.splitlines()]
        if not points or any(len(p) != 2 or not all(0 <= c <= 1 for c in p) for p in points):
            return None
        # A single robust anchor prevents subject tracking jitter between frames.
        return median(p[0] for p in points), median(p[1] for p in points)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _cover(width: int, height: int) -> str:
    # Crop before scaling so a wide input never needs an oversized intermediate raster.
    return (
        "crop='min(iw,ih*9/(16*sar))':'min(ih,iw*sar*16/9)':exact=1,"
        f"scale={width}:{height},setsar=1"
    )


def _reframe(point: tuple[float, float], frames: int, push: bool) -> str:
    # Interpolate a floating-point window. Integer crop steps visibly jitter on slow moves.
    progress = f"((1-cos(PI*in/{frames - 1}))/2)" if push else "1"
    inset = 0.16 if push else 0.20

    def edges(size: str, center: float) -> tuple[str, str]:
        start = min(inset, max(0, center - (1 - inset) / 2))
        return f"{size}*{start:.5f}*{progress}", f"{size}*(1-{inset - start:.5f}*{progress})"

    left, right = edges("W", point[0])
    top, bottom = edges("H", point[1])
    return (
        f"perspective=x0={left}:y0={top}:x1={right}:y1={top}:x2={left}:y2={bottom}:"
        f"x3={right}:y3={bottom}:eval=frame:interpolation=cubic"
    )


def generate(
    source: Path, target: Path, duration_ms: int, feedback: str, *, start_ms: int = 0
) -> dict:
    """Use Hypit's cumulative frame boundaries, starting media at zero and looping if short."""
    if (
        type(duration_ms) is not int
        or not 500 <= duration_ms <= 60000
        or type(start_ms) is not int
        or not 0 <= start_ms <= 60000 - duration_ms
        or not source.is_file()
        or target.exists()
    ):
        raise ValueError("请检查镜头时长、原片与样片路径。")
    actions = instructions(feedback)
    frames = ((start_ms + duration_ms) * FPS + 500) // 1000 - (start_ms * FPS + 500) // 1000
    inputs = (
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-protocol_whitelist",
        "file",
        "-f",
        "mov",
        "-stream_loop",
        "-1",
        "-i",
        str(source.resolve()),
        "-map",
        "0:V:0",
        "-an",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
    )
    point = None
    description = "本机调色"
    try:
        with TemporaryDirectory(prefix="vwb-picture-") as folder:
            work = Path(folder)
            filters = [f"fps={FPS}", _cover(720, 1280), "format=yuv420p"]
            if "推近" in actions or "特写" in actions:
                point = _focus(work, inputs, frames)
                description = "Vision 智能取景" if point else "未获得智能焦点 · 已居中取景"
                filters.append(_reframe(point or (0.5, 0.5), frames, "推近" in actions))
            filters.extend(_TONES[a] for a in actions if a in _TONES)
            _run(
                work,
                *inputs,
                "-vf",
                ",".join(filters),
                "-frames:v",
                str(frames),
                "-c:v",
                "libx264",
                "-threads",
                "4",
                "-preset",
                "veryfast",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "shot.mp4",
                timeout=90,
            )
            streams = json.loads(
                _run(
                    work,
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=width,height,nb_frames",
                    "-of",
                    "json",
                    "shot.mp4",
                    timeout=10,
                )
            ).get("streams")
            if streams != [{"width": 720, "height": 1280, "nb_frames": str(frames)}]:
                raise ValueError("替换样片的画幅、帧数或轨道不符合要求。")
            with (work / "shot.mp4").open("rb") as clip, target.open("xb") as destination:
                shutil.copyfileobj(clip, destination)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise ValueError("本机样片生成失败。请检查素材和 FFmpeg。") from exc
    return {
        "engine": "vision" if point else "local",
        "summary": f"{description} · {'、'.join(actions)}",
        "focus": list(point) if point else None,
    }
