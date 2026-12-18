"""Only local synthetic frames, never an account or network request."""

import json
import subprocess

import pytest

from app.integrations import shot_picture as picture


@pytest.mark.parametrize(
    ("request_text", "actions"),
    [
        ("智能推近主体 暖一点", ["推近", "暖色"]),
        ("突出产品特写", ["特写"]),
        ("调亮画面", ["提亮"]),
        ("降低亮度、调冷", ["冷色", "压暗"]),
        ("Zoom in on the product, slightly warmer.", ["推近", "暖色"]),
    ],
)
def test_explicit_instructions(request_text, actions):
    assert picture.instructions(request_text) == actions


@pytest.mark.parametrize(
    "feedback",
    ["不要调亮", "压暗再调亮", "推近换背景", "换物", "调暖调冷", "调暗;movie=/etc/test", "主体"],
)
def test_unsupported_or_ambiguous_requests_do_not_start_a_process(tmp_path, monkeypatch, feedback):
    source = tmp_path / "source.mp4"
    source.touch()
    monkeypatch.setattr(picture, "_run", lambda *a, **kw: pytest.fail("started process"))
    with pytest.raises(ValueError, match="支持"):
        picture.generate(source, tmp_path / "preview.mp4", 600, feedback)


def test_focus_uses_median_and_rejects_invalid_coordinates(tmp_path, monkeypatch):
    monkeypatch.setattr(picture, "vision_ready", lambda: True)

    def sample(work, *args, **kwargs):
        if args[0] == "swift":
            return next(results)
        for i in range(3):
            (work / f"sample-{i}.jpg").touch()

    monkeypatch.setattr(picture, "_run", sample)
    results = iter(["0.15 0.3\n0.95 0.65\n0.2 0.25", "nan 0.5", "1.2 -0.5", ""])
    assert picture._focus(tmp_path, ("ffmpeg",), 90) == (0.2, 0.3)
    for _ in range(3):
        assert picture._focus(tmp_path, ("ffmpeg",), 90) is None


def test_silent_loop_cover_and_cumulative_frame_rounding(tmp_path, monkeypatch):
    source = tmp_path / "landscape.mp4"
    target = tmp_path / "shot.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=160x90:r=30:d=0.3",
            "-f",
            "lavfi",
            "-i",
            "sine=d=0.3",
            "-c:v",
            "mpeg4",
            str(source),
        ],
        check=True,
    )
    monkeypatch.setattr(picture, "vision_ready", lambda: False)
    # 550 ms + 550 ms ends at frame 33, with 17 frames already consumed.
    info = picture.generate(source, target, 550, "智能推近主体、调暖", start_ms=550)
    assert info["engine"] == "local" and info["focus"] is None
    assert "居中" in info["summary"]
    streams = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,nb_frames,width,height,r_frame_rate,sample_aspect_ratio",
                "-of",
                "json",
                str(target),
            ]
        )
    )["streams"]
    assert streams == [
        dict(
            codec_type="video",
            width=720,
            height=1280,
            nb_frames="16",
            r_frame_rate="30/1",
            sample_aspect_ratio="1:1",
        )
    ]
    with pytest.raises(ValueError):
        picture.generate(source, target, 550, "压暗")
