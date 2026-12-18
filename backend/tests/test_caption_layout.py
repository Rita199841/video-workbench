"""P5 subtitle positioning, old snapshot compatibility and real local raster checks."""

import json
import shutil
import subprocess

import pytest
from pydantic import ValidationError

from app.integrations import hypit
from app.integrations.caption_style import CaptionStyle

STYLE = {"x": 240, "y": 300, "font_size": 46}


@pytest.mark.parametrize(
    "invalid",
    [
        {"x": 35},
        {"x": 685},
        {"y": 63},
        {"y": 1217},
        {"font_size": 23},
        {"font_size": 89},
        {"font_size": "46"},
        {"x": True},
        {"y": 65.5},
        {"font": "other"},
    ],
)
def test_style_strict_bounds(invalid):
    with pytest.raises(ValidationError):
        CaptionStyle.model_validate(STYLE | invalid)


def test_compilation_preserves_layout_and_keeps_input_out_of_commands(tmp_path, monkeypatch):
    commands = []

    def fake_run(cwd, *args, **kwargs):
        commands.append(args)
        if "-show_entries" in args:
            return "5.0"
        return "".join(
            f"lavfi.bbox.{k}={v}\n" for k, v in dict(x1=660, y1=1516, w=120, h=40).items()
        )

    monkeypatch.setattr(hypit, "_run", fake_run)
    text = "Sample {\\pos(0,0)}\\N\nDialogue: 0,fake"
    shot = {"asset_version_id": "a", "duration_ms": 1500, "subtitle": text, "caption_style": STYLE}
    assert (
        hypit._compile(tmp_path, [shot], {"a": tmp_path / "source.mp4"}, "ffmpeg", "ffprobe") == 45
    )
    assert json.loads((tmp_path / "shots.json").read_text()) == [
        dict(shot, src="./assets/video-0.mp4")
    ]
    assert "pad=720:1280:180:280" in " ".join(commands[-1])
    assert all("Sample" not in " ".join(command) for command in commands)
    assert "Sample" not in (tmp_path / "main.svml").read_text()
    ass = (tmp_path / "caption.ass").read_text()
    assert ass.count("\nDialogue:") == 1
    assert r"\pos" not in ass and r"\N" not in ass


def test_real_raster_respects_position_size_and_wraps_inside_safe_area(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or b" ass " not in subprocess.check_output([ffmpeg, "-hide_banner", "-filters"]):
        pytest.skip("Local ffmpeg with libass required")
    (tmp_path / "assets").mkdir()

    def bounds(number, text, **overrides):
        hypit._caption(tmp_path, ffmpeg, number, text, STYLE | overrides)
        pixels = subprocess.check_output(
            [
                ffmpeg,
                "-v",
                "error",
                "-i",
                str(tmp_path / f"assets/title-{number}.png"),
                "-vf",
                "alphaextract",
                "-f",
                "rawvideo",
                "-",
            ]
        )
        assert len(pixels) == 720 * 1280
        points = [i for i, v in enumerate(pixels) if v]
        left = min(i % 720 for i in points)
        right = max(i % 720 for i in points)
        top, bottom = points[0] // 720, points[-1] // 720
        assert 24 <= left < right < 696 and 24 <= top < bottom < 1256
        return (left + right) / 2, (top + bottom) / 2, bottom - top + 1

    x, y, small = bounds(0, "Sample", font_size=24)
    assert abs(x - 240) < 2 and abs(y - 300) < 2
    x, y, large = bounds(1, "Sample", x=480, y=902, font_size=72)
    assert abs(x - 480) < 2 and abs(y - 902) < 2 and large > small
    assert bounds(2, "示例字幕" * 32, x=36, y=64, font_size=88)[2] > 3 * large
    assert bounds(3, "W" * 128, x=684, y=1216, font_size=88)[2] > 3 * large
