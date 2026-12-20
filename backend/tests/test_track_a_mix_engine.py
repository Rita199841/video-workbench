"""Synthetic MP4 acceptance tests for the local Track A worker."""

import shutil
import subprocess
from array import array
from itertools import pairwise

import pytest

from app.integrations.track_a import mix
from app.integrations.track_a.mix import Shot, render

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg is required"
)


def ffmpeg(*args):
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", *args],
        stdout=subprocess.PIPE,
        check=True,
        timeout=30,
    ).stdout


def clip(path, color="red", *, video_seconds=1, audio=None):
    args = ["-f", "lavfi", "-i", f"color={color}:s=64x64:r=25:d={video_seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", audio, "-c:a", "aac"]
    ffmpeg(*args, "-c:v", "mpeg4", path)
    return path


def pixels(path):
    raw = ffmpeg("-i", path, "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1")
    return list(zip(raw[::3], raw[1::3], raw[2::3], strict=True))


def test_real_cuts_have_exact_boundaries_and_never_inherit_audio(tmp_path):
    red = clip(tmp_path / "red.mp4", audio="sine=f=350:d=1")
    blue = clip(tmp_path / "blue.mp4", "blue")
    output = tmp_path / "review.mp4"
    shots = [
        Shot(red, 0, 1000, 17),
        Shot(blue, 250, 750, 30),  # Exactly 0.75x at a fractional 25 fps in-point.
        Shot(red, 975, 25, 1),
    ]
    assert render(shots, output) == [17, 30, 1]
    colors = pixels(output)
    assert len(colors) == 48
    assert all(r > 220 and b < 20 for r, _, b in colors[:17] + colors[-1:])
    assert all(b > 220 and r < 20 for r, _, b in colors[17:47])
    audio = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "csv",
            output,
        ],
        timeout=15,
    )
    assert audio == b""
    with pytest.raises(ValueError):
        mix._check(output, 49)
    with pytest.raises(ValueError):
        render(shots, output)


def test_real_in_point_and_independently_selected_sound(tmp_path):
    source = tmp_path / "two-colors.mp4"
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=red:s=64x64:r=25:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=f=300:d=2",
        "-vf",
        "drawbox=color=blue:t=fill:enable='gte(t,1.6)'",
        "-c:v",
        "mpeg4",
        "-c:a",
        "aac",
        source,
    )
    sound = clip(tmp_path / "authorized.mp4", "lime", audio="sine=f=1000:d=1")
    output = tmp_path / "review.mp4"
    assert render([Shot(source, 1600, 400, 12)], output, sound) == [12]
    assert all(blue > 220 for _, _, blue in pixels(output))
    pcm = ffmpeg("-i", output, "-vn", "-ar", "12000", "-ac", "1", "-f", "s16le", "pipe:1")
    samples = array("h", pcm)[:4800]
    # 0.4 seconds of the 1 kHz authorized tone, not the picture's own 300 Hz.
    assert len(samples) == 4800
    assert 395 <= sum(x < 0 <= y for x, y in pairwise(samples)) <= 405


def test_bad_or_short_picture_never_produces_a_review_file(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not an MP4")
    short = clip(tmp_path / "short.mp4", video_seconds=0.6, audio="sine=d=1")
    whole = clip(tmp_path / "whole.mp4")
    output = tmp_path / "review.mp4"
    for shot in (
        Shot(broken, 0, 1000, 30),
        Shot(short, 0, 1000, 30),  # Container time includes longer audio.
        Shot(whole, 251, 749, 30),
    ):
        with pytest.raises(ValueError):
            render([shot], output)
        assert not output.exists()


@pytest.mark.parametrize("audio", [None, "sine=d=0.2", "anullsrc=d=1"])
def test_missing_short_or_silent_sound_never_falls_back_to_clip_audio(tmp_path, audio):
    source = clip(tmp_path / "picture.mp4", audio="sine=d=1")
    sound = clip(tmp_path / "sound.mp4", audio=audio)
    output = tmp_path / "review.mp4"
    with pytest.raises(ValueError):
        render([Shot(source, 0, 1000, 30)], output, sound)
    assert not output.exists()
