"""Shared fixtures including a real FFmpeg-generated multi-scene synthetic video."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.integrations.media_prep.ffmpeg_tools import find_ffmpeg, run_command
from app.integrations.plugin_contracts import PackConfig, validate_pack

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="session")
def generic_pack() -> PackConfig:
    raw = json.loads((Path(__file__).with_name("example-generic-pack.json")).read_text("utf-8"))
    return validate_pack(raw)


@pytest.fixture(scope="session")
def multi_scene_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Create a 4.8s 1080x1920 vertical MP4 with 4 hard-cut scenes + audio."""
    work = tmp_path_factory.mktemp("synth_video")
    out_mp4 = work / "four_scenes_1080x1920.mp4"
    ffmpeg = find_ffmpeg()

    # Distinct high-contrast patterns + 1 pure-black scene so scene_detect & blackdetect fire.
    filter_complex = (
        "color=c=red:s=1080x1920:r=30:d=1.2[v0];"
        "testsrc2=s=1080x1920:r=30:d=1.2[v1];"
        "color=c=black:s=1080x1920:r=30:d=1.2[v2];"
        "smptebars=s=1080x1920:r=30:d=1.2[v3];"
        "[v0][v1][v2][v3]concat=n=4:v=1:a=0[v];"
        "sine=frequency=440:sample_rate=48000:duration=4.8[a]"
    )
    run_command(
        [
            ffmpeg,
            "-nostdin",
            "-y",
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ],
        timeout=60.0,
    )
    return out_mp4
