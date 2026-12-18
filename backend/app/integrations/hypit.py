"""Compile an approved real-clip plan to a local Hypit 0.3.8 review cut."""

import json
import os
import shutil
import subprocess
import sys
import unicodedata
from decimal import Decimal, InvalidOperation
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from uuid import UUID
from zipfile import ZipFile

from app.core.config import get_settings
from app.integrations.caption_style import CaptionStyle
from app.integrations.hypit_audio import FPS, RATE, AudioPlan, frame_at, prepare, verify_mix

DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def dimensions() -> tuple[int, int]:
    width = int(get_settings().hypit_output_width)
    return width, width * 16 // 9


def _tools() -> tuple[str, str, str, str]:
    if os.name != "posix":
        raise RuntimeError("本地渲染 Worker 需要 Linux 或 macOS。")
    chrome = os.getenv("HYPIT_CHROME") or (
        shutil.which("google-chrome") or shutil.which("chromium") or DEFAULT_CHROME
    )
    paths = [
        shutil.which(name)
        for name in (os.getenv("HYPIT_BIN", "hypit"), chrome, "ffmpeg", "ffprobe")
    ]
    if not all(paths) or not shutil.which("node"):
        raise RuntimeError("Hypit 本地渲染需要 CLI、Node、Chrome、FFmpeg 和 FFprobe。")
    return tuple(os.path.abspath(p) for p in paths)


def ready() -> bool:
    try:
        _tools()
        return True
    except RuntimeError:
        return False


def _run(directory: Path, *args: str, timeout: int = 60) -> str:
    # Do not forward server credentials, user profiles, API endpoints or Node options.
    env = {
        key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TMPDIR") if key in os.environ
    }
    env["HOME"] = str(directory)
    result = subprocess.run(
        args,
        cwd=directory,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        check=True,
    )
    return result.stdout.decode()


def _escape(text: str) -> str:
    return text.replace("\\", "\\\u2060").replace("{", r"\{").replace("}", r"\}")


def _wrap_word(word: str, size: int) -> str:
    # libass wraps at spaces but does not always split CJK or long unbroken tokens.
    # Insert only our own hard breaks, keeping user-entered ASS escapes inert.
    lines = []
    # Measure in tenths of a pixel for the 580 px text column.
    start = width = 0
    for i, char in enumerate(word):
        if unicodedata.combining(char):
            continue
        wide = unicodedata.east_asian_width(char) in "WF" or char in "MW@"
        advance = size * (10 if wide else 6)
        if width + advance > 5800:
            lines.append(_escape(word[start:i]))
            start = i
            width = 0
        width += advance
    lines.append(_escape(word[start:]))
    return r"\N".join(lines)


def _place(directory: Path, inputs: tuple[str, ...], layout: CaptionStyle) -> str:
    # Measure actual glyphs including the outline and shadow, independent of OS font metrics.
    info = _run(
        directory,
        *inputs,
        "-vf",
        "ass=caption.ass:alpha=1,alphaextract,bbox=min_val=1,metadata=print:file=-",
        "-frames:v",
        "1",
        "-f",
        "null",
        "-",
    )
    bounds = {}
    for line in info.splitlines():
        if line.startswith("lavfi.bbox."):
            key, value = line.removeprefix("lavfi.bbox.").split("=", 1)
            bounds[key] = int(value)
    if not bounds:
        raise ValueError("字幕没有可显示的文字。")
    x, y = bounds["x1"], bounds["y1"]
    w, h = bounds["w"], bounds["h"]
    if x == 0 or y == 0 or x + w == 1440 or y + h == 3072:
        raise ValueError("字幕超出排版范围。请缩短文字或减小字号。")
    # Maintain 24 px of clearance. Scale only if moving alone cannot fit the whole block.
    ratio = min(1, 672 / w, 1232 / h)
    width, height = max(1, int(w * ratio)), max(1, int(h * ratio))
    left = max(24, min(layout.x - width // 2, 696 - width))
    top = max(24, min(layout.y - height // 2, 1256 - height))
    return (
        f",crop={w}:{h}:{x}:{y},scale={width}:{height},"
        f"pad=720:1280:{left}:{top}:color=black@0,setsar=1"
    )


def _caption(
    directory: Path, ffmpeg: str, number: int, text: str, caption_style: dict | None = None
) -> None:
    # Rasterize user text locally as data. SVML references only generated filenames.
    words = text.replace("\x00", "\ufffd").split()
    layout = CaptionStyle.model_validate(caption_style) if caption_style is not None else None
    if layout:
        # Extra room to measure wrapped lines before placing them on the final canvas.
        width, height, size, margins = 1440, 3072, layout.font_size, "5,430,430,0"
        text = " ".join(_wrap_word(word, size) for word in words)
    else:
        width, height, size, margins = 720, 1280, 46, "2,70,70,265"
        text = " ".join(_wrap_word(word, size) for word in words)
    font = "Hiragino Sans GB" if sys.platform == "darwin" else "Noto Sans CJK SC"
    style = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Main,{font},{size},&H00FFFFFF,&H00000000,&H000A1118,&H80162430,-1,"
        f"0,0,0,100,100,0,0,1,3,2,{margins},1\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,0:01:00.00,Main,,0,0,0,,{text}\n"
    )
    (directory / "caption.ass").write_text(style, encoding="utf-8")
    inputs = (
        ffmpeg,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=black@0:s={width}x{height},format=rgba",
    )
    placement = _place(directory, inputs, layout) if layout else ""
    _run(
        directory,
        *inputs,
        "-vf",
        "ass=caption.ass:alpha=1" + placement,
        "-frames:v",
        "1",
        "-update",
        "1",
        f"assets/title-{number}.png",
    )


def _mute(directory: Path, ffmpeg: str, source: Path, target: str) -> None:
    _run(
        directory,
        ffmpeg,
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-f",
        "mov",
        "-i",
        str(source.resolve()),
        "-map",
        "0:V:0",
        "-c:v",
        "copy",
        "-an",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-movflags",
        "+faststart",
        target,
        timeout=300,
    )


class InvalidVideoSpan(ValueError):
    """The muted picture does not cover its longest assigned shot."""


def _require_video_span(directory: Path, ffprobe: str, path: str, required_ms: int) -> None:
    # Container duration may include a longer audio track. Check the muted video itself.
    raw = _run(
        directory,
        ffprobe,
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-f",
        "mov",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=duration",
        "-of",
        "default=nw=1:nk=1",
        path,
    )
    try:
        duration = Decimal(raw.strip())
    except InvalidOperation as exc:
        raise InvalidVideoSpan("无法确认素材画面时长。") from exc
    if not duration.is_finite() or duration * 1000 < required_ms - 1:
        raise InvalidVideoSpan("素材画面时长不足以覆盖分镜。")


def _media_id(shot: dict) -> str:
    return str(shot.get("picture_id") or shot["asset_version_id"])


def _compile(
    directory: Path,
    shots: list[dict],
    clips: dict[str, Path],
    ffmpeg: str,
    ffprobe: str,
    audio: AudioPlan | None = None,
) -> int:
    """Turn fixed, cumulative boundaries into a frame-accurate, reopenable project."""
    media, windows, picture, captions = [], [], [], []
    # All shots start at the beginning of their source. Check the longest use once.
    required_ms: dict[str, int] = {}
    start = 0
    for shot in shots:
        key = _media_id(shot)
        end = start + shot["duration_ms"]
        needed = shot["duration_ms"]
        if shot.get("picture_id"):
            needed = (frame_at(end) - frame_at(start)) * 1000 // FPS
        required_ms[key] = max(required_ms.get(key, 0), needed)
        start = end
    sources: dict[str, int] = {}
    elapsed_ms = frame = 0
    for i, shot in enumerate(shots):
        key = _media_id(shot)
        if key not in sources:
            index = len(sources)
            sources[key] = index
            path = f"assets/video-{index}.mp4"
            _mute(directory, ffmpeg, clips[key], path)
            _require_video_span(directory, ffprobe, path, required_ms[key])
            media.append(
                f'<asset:Video id="source-{index}" src="./assets/video-{index}.mp4"/>\n'
                f'<op:Normalize id="clip-{index}" source={{source-{index}}} clock={{clock}} '
                'video="primary-moving" audio="none" span-authority="video"/>'
            )
        elapsed_ms += shot["duration_ms"]
        end = frame_at(elapsed_ms)
        windows.append(f'<time:Window id="s{i}" from="{frame}f" until="{end}f"/>')
        frame = end
        picture.append(
            f'<visual:Clip id="shot-{i}" media={{clip-{sources[key]}.media}} '
            f'during={{edit.s{i}}} frame={{full}} z="10" fit="cover">'
            '<visual:Map rate="1" wrap-from="start" wrap-until="end"/></visual:Clip>'
        )
        title = shot["subtitle"].strip()
        if title and not audio:
            _caption(directory, ffmpeg, i, title, shot.get("caption_style"))
            media.append(f'<asset:Image id="title-{i}" src="./assets/title-{i}.png"/>')
            captions.append(
                f'<visual:Clip id="sub-{i}" image={{title-{i}}} extent={{size}} '
                f'during={{edit.s{i}}} frame={{full}} z="20" fit="contain"/>'
            )

    audio_tracks, film_audio = [], []
    if audio:
        for name in ("narration", "score"):
            media.append(
                f'<asset:Audio id="{name}" src="./assets/{name}.wav"/>\n'
                f'<op:Normalize id="{name}-media" source={{{name}}} clock={{clock}} '
                'video="none" audio="default" span-authority="audio"/>'
            )
            audio_tracks.extend(
                [
                    f'<audio:Track id="{name}-track" timeline={{edit.timeline}}>',
                    f'<audio:Clip id="{name}-clip" source={{{name}-media.media}} '
                    "during={edit.window}/>",
                    "</audio:Track>",
                ]
            )
            film_audio.append(f"<film:Track source={{{name}-track.audio}}/>")
        for i, cue in enumerate(audio.words):
            if layout := shots[cue.shot_number - 1].get("caption_style"):
                _caption(directory, ffmpeg, i, cue.text, layout)
            else:
                _caption(directory, ffmpeg, i, cue.text)
            media.append(f'<asset:Image id="title-{i}" src="./assets/title-{i}.png"/>')
            windows.append(
                f'<time:Window id="word-{i}" from="{frame_at(cue.start_ms)}f" '
                f'until="{frame_at(cue.end_ms)}f"/>'
            )
            captions.append(
                f'<visual:Clip id="sub-{i}" image={{title-{i}}} extent={{size}} '
                f'during={{edit.word-{i}}} frame={{full}} z="20" fit="contain"/>'
            )

    width, height = dimensions()
    lines = [
        '<?svml using="@hypit/markup@1"?>',
        "<svml>",
        '<import as="asset" from="@hypit/media@1"/>',
        '<import as="op" from="@hypit/media-operations@1"/>',
        '<import as="space" from="@hypit/spatial@1"/>',
        '<import as="time" from="@hypit/timeline-author@1"/>',
        '<import as="visual" from="@hypit/visual-track@1"/>',
        '<import as="film" from="@hypit/film@1"/>',
        '<import as="html" from="@hypit/html-video@1"/>',
        *(['<import as="audio" from="@hypit/audio-track@1"/>'] if audio else []),
        '<import as="look" source="./look.svs"/>',
        f'<space:Canvas id="canvas" width="{width}" height="{height}"/>',
        '<space:Frame id="full" within={canvas.bounds} left="0%" top="0%" '
        'right="100%" bottom="100%"/>',
        f'<space:Extent id="size" width="{width}" height="{height}"/>',
        f'<time:Clock id="clock" frame-rate="{FPS}"/>',
        *media,
        f'<time:Timeline id="edit" clock={{clock}} end="{frame}f">',
        *windows,
        "</time:Timeline>",
        '<visual:Track id="picture" timeline={edit.timeline}>',
        *picture,
        "</visual:Track>",
    ]
    if captions:
        lines.extend(
            ['<visual:Track id="captions" timeline={edit.timeline}>', *captions, "</visual:Track>"]
        )
    lines.extend(
        [
            *audio_tracks,
            '<film:Film id="main" canvas={canvas.canvas} timeline={edit.timeline} '
            "appearance={look.film.main}>",
            "<film:Track source={picture.visual}/>",
            "<film:Track source={captions.visual}/>" if captions else "",
            *film_audio,
            "</film:Film>",
            '<html:Video id="final" composition={main.composition} timeline={edit.timeline}/>',
            "</svml>",
        ]
    )
    (directory / "main.svml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (directory / "look.svs").write_text(
        '<?svml using="@hypit/recipe@1"?>\n'
        '<sheet version="1">\n  film.main { background: #101627; }\n</sheet>\n'
    )
    (directory / "main.svrun").write_text(
        '<?svml using="@hypit/markup/run@1"?>\n<svrun version="1">\n'
        '<author source="./main.svml"/>\n<target output="final.video"/>\n</svrun>\n'
    )
    (directory / "package.json").write_text(
        '{"name":"workbench-edit","version":"1.0.0","private":true,'
        '"type":"module","hypit":{"project":true}}\n'
    )
    # The portable project needs the actual mapping, not the Brief or review notes.
    mapping = [
        {
            "asset_version_id": str(s["asset_version_id"]),
            "src": f"./assets/video-{sources[_media_id(s)]}.mp4",
            "duration_ms": s["duration_ms"],
            "subtitle": s["subtitle"],
            **{k: s[k] for k in ("caption_style", "picture_id", "picture_sha256") if k in s},
        }
        for s in shots
    ]
    (directory / "shots.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return frame


def _build(directory: Path, cli: str, chrome: str, ffmpeg: str, ffprobe: str) -> int:
    common = {"ffmpegPath": ffmpeg, "ffprobePath": ffprobe, "defaultConcurrency": 1}
    profile = {
        "format": "hypit.runtime-local@1",
        "dataRoot": ".hypit/runtime-data",
        "credentials": {},
        "endpoints": {
            "media.local": {"use": "@hypit/media-local", "config": common},
            "html.local": {
                "use": "@hypit/provider-html-local",
                "config": {
                    **common,
                    "chromePath": chrome,
                    "workers": 1,
                    "browserCapacity": 1,
                },
            },
        },
    }
    (directory / "hypit.runtime.json").write_text(json.dumps(profile))
    runtime = ("--runtime", "./hypit.runtime.json")
    args = ("main.svrun", *runtime, "--json")
    _run(directory, cli, "check", "main.svrun")
    plan = json.loads(_run(directory, cli, "plan", *args))
    count = plan.get("localRequestCount")
    if (
        plan.get("ok") is not True
        or plan.get("targets") != ["final.video"]
        or type(count) is not int
        or count < 1
        or plan.get("providerRequestCount") != 0
        or plan.get("requestCount") != count
    ):
        raise RuntimeError("Hypit 计划未通过本地执行校验。")
    try:
        reply = _run(
            directory, cli, "build", *args, "--follow", "--max-wait-ms", "660000", timeout=720
        )
        build = json.loads(reply)["build"]
        if build["result"]["state"] != "complete" or build["work"]["outcome"] != "complete":
            raise RuntimeError("Hypit 未完成渲染。")
        _run(directory, cli, "get", build["id"], "--output", "final.video", "--to", "render.mp4")
    finally:
        # Detaching from --follow does not stop a Build. This profile owns exactly one job.
        _run(directory, cli, "runtime", "down", *runtime)
    return count


def _verify(
    directory: Path, ffmpeg: str, ffprobe: str, frames: int, *, voiced: bool = False
) -> None:
    info = json.loads(
        _run(
            directory,
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames,duration,start_time",
            "-of",
            "json",
            "final.mp4",
        )
    )
    streams = info["streams"]
    width, height = dimensions()
    if (
        len(streams) != (2 if voiced else 1)
        or streams[0].get("codec_type") != "video"
        or streams[0].get("codec_name") != "h264"
        or streams[0].get("width") != width
        or streams[0].get("height") != height
        or streams[0].get("avg_frame_rate") != f"{FPS}/1"
        or streams[0].get("nb_frames") != str(frames)
    ):
        raise RuntimeError("输出视频规格或帧数不符合已确认的分镜。")
    if voiced:
        sound = streams[1]
        try:
            starts = (0.0, float(streams[0]["start_time"]), float(sound["start_time"]))
            durations = (frames / FPS, float(streams[0]["duration"]), float(sound["duration"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("无法校验画面与混音的时长和起始偏移。") from exc
        # Compare both streams with each other and the planned cut. Decoded PCM
        # has no timestamps, and equal durations alone do not guarantee alignment.
        ends = tuple(start + length for start, length in zip(starts, durations, strict=True))
        if (
            sound.get("codec_type") != "audio"
            or sound.get("codec_name") != "aac"
            or any(
                not all(map(isfinite, times)) or max(times) - min(times) > 1 / FPS + 1e-6
                for times in (starts, durations, ends)
            )
        ):
            raise RuntimeError("请检查画面与混音的时长和起止偏移。")
    _decode(directory, ffmpeg, frames, voiced=voiced)


def _decode(directory: Path, ffmpeg: str, frames: int, *, voiced: bool) -> None:
    decode = (
        ffmpeg,
        "-v",
        "error",
        "-xerror",
        "-protocol_whitelist",
        "file",
        "-f",
        "mov",
        "-i",
        "final.mp4",
        "-map",
        "0:V:0",
        "-f",
        "null",
        "-",
    )
    if not voiced:
        _run(directory, *decode, timeout=600)
        return
    # A valid, full-length AAC stream can still contain only silence.
    with TemporaryDirectory(dir=directory) as tmp:
        pcm = Path(tmp) / "mix.pcm"
        _run(
            directory,
            *decode,
            "-map",
            "0:a:0",
            "-t",
            "61",
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-f",
            "s16le",
            str(pcm),
            timeout=600,
        )
        verify_mix(pcm, frames)


def _package(directory: Path, shots: list[dict], audio: AudioPlan | None) -> None:
    names = ["main.svml", "main.svrun", "look.svs", "package.json", "shots.json"]
    count = len({_media_id(s) for s in shots})
    names.extend(f"assets/video-{i}.mp4" for i in range(count))
    if audio:
        names.extend(["audio.json", "assets/narration.wav", "assets/score.wav"])
    names.extend(f"assets/title-{i}.png" for i in range(len(audio.words if audio else shots)))
    with ZipFile(directory / "project.zip", "x") as bundle:
        for name in names:
            file = directory / name
            if file.resolve() != file or not file.is_file() or not file.stat().st_size:
                raise ValueError("工程依赖文件无效。")
            bundle.write(file, name)


def render(
    directory: Path,
    shots: list[dict],
    clips: dict[str, Path],
    *,
    soundtrack: tuple[AudioPlan, Path, Path] | None = None,
) -> tuple[Path, Path]:
    """Use a fresh job directory and already authorized, private source copies."""
    cli, chrome, ffmpeg, ffprobe = _tools()
    import fcntl

    if not 1 <= len(shots) <= 60:
        raise ValueError("镜头数量超出范围。")
    for shot in shots:
        key = _media_id(shot)
        if (
            str(UUID(key)) != key
            or shot.get("mode") != "real_clip"
            or key not in clips
            or clips[key].is_symlink()
            or not clips[key].is_file()
            or type(shot["duration_ms"]) is not int
            or not 500 <= shot["duration_ms"] <= 60000
            or not shot["subtitle"].strip()
        ):
            raise ValueError("请核对授权素材版本、字幕与镜头时长。")
    if sum(s["duration_ms"] for s in shots) > 60000 or directory.is_symlink():
        raise ValueError("制作时长或目录无效。")
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = Path(gettempdir()) / f"video-workbench-hypit-{os.getuid()}.lock"
    with os.fdopen(os.open(lock, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if any(directory.iterdir()):
            raise ValueError("请为每次渲染提供新的空目录。")
        (directory / "assets").mkdir()
        audio = soundtrack[0] if soundtrack else None
        if soundtrack:
            prepare(directory, shots, *soundtrack)
        frames = _compile(directory, shots, clips, ffmpeg, ffprobe, audio)
        count = _build(directory, cli, chrome, ffmpeg, ffprobe)
        if audio:
            (directory / "render.mp4").rename(directory / "final.mp4")
        else:
            # Hypit may emit a silent AAC channel. Silent cuts must have no audio stream.
            _mute(directory, ffmpeg, directory / "render.mp4", "final.mp4")
        _verify(directory, ffmpeg, ffprobe, frames, voiced=bool(audio))
        _package(directory, shots, audio)
        receipt = {"local_requests": count, "provider_requests": 0, "frame_count": frames}
        if audio:
            receipt.update(spec="hypit-voiced@1", word_count=len(audio.words))
        (directory / "delivery.json").write_text(json.dumps(receipt), encoding="utf-8")
    return directory / "final.mp4", directory / "main.svml"
