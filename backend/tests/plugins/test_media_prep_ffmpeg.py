"""Real FFmpeg tests for probe, scene detect, black filter, proxy, thumbnails, and slicing."""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

from app.integrations.media_prep.probe import probe_video
from app.integrations.media_prep.proxy import (
    build_contact_sheet,
    build_proxy,
    extract_shot_thumbnails,
)
from app.integrations.media_prep.scene_detect import _merge_short_boundaries, detect_shots
from app.integrations.media_prep.slicer import slice_shots


def test_probe_detects_resolution_audio_and_hash(multi_scene_video: Path) -> None:
    probe = probe_video(multi_scene_video)
    assert probe.width == 1080
    assert probe.height == 1920
    assert probe.fps == 30.0
    assert 4700 <= probe.duration_ms <= 4900
    assert probe.has_audio is True
    assert probe.audio_sample_rate == 48000
    assert probe.is_4k is False
    assert len(probe.sha256) == 64


def test_scene_detect_finds_hard_cuts_and_flags_black_segment(multi_scene_video: Path) -> None:
    probe = probe_video(multi_scene_video)
    shots = detect_shots(probe, source_id="TEST01", scene_threshold=0.30, min_shot_ms=500)

    assert len(shots) == 4
    assert shots[0].start_ms == 0
    assert shots[-1].end_ms == probe.duration_ms
    for prev, curr in pairwise(shots):
        assert prev.end_ms == curr.start_ms

    black_shots = [s for s in shots if s.is_black_filtered]
    assert len(black_shots) == 1
    assert black_shots[0].shot_index == 3
    assert black_shots[0].black_ratio >= 0.85


def test_merge_short_boundaries_handles_micro_cuts_and_max_split() -> None:
    merged = _merge_short_boundaries([200, 1500, 1700, 5000], 6000, min_shot_ms=600)
    assert merged == [(0, 1700), (1700, 5000), (5000, 6000)]

    split = _merge_short_boundaries([], 10_000, min_shot_ms=1000, max_shot_ms=4000)
    assert split == [(0, 4000), (4000, 8000), (8000, 10_000)]


def test_proxy_thumbnails_contact_sheet_and_master_slicing(
    multi_scene_video: Path, tmp_path: Path
) -> None:
    probe = probe_video(multi_scene_video)
    shots = detect_shots(probe, source_id="TEST02", scene_threshold=0.30, min_shot_ms=500)

    proxy = build_proxy(probe, tmp_path / "proxy.mp4")
    assert Path(proxy.proxy_path).is_file()
    assert proxy.within_astra_limit is True
    assert max(proxy.width, proxy.height) <= 1280

    with_thumbs = extract_shot_thumbnails(Path(proxy.proxy_path), shots, tmp_path / "thumbs")
    assert all(s.thumbnail_path and Path(s.thumbnail_path).is_file() for s in with_thumbs)

    sheet = build_contact_sheet(with_thumbs, tmp_path / "sheet.jpg", columns=2)
    assert sheet is not None and sheet.is_file()

    sliced = slice_shots(probe, with_thumbs, tmp_path / "slices", skip_black_filtered=True)
    # 3 non-black shots sliced from original 1080x1920 master; black shot skipped
    non_black = [s for s in sliced if not s.is_black_filtered]
    black = [s for s in sliced if s.is_black_filtered]
    assert len(non_black) == 3
    assert len(black) == 1
    assert black[0].sliced_path is None

    for shot in non_black:
        assert shot.sliced_path and Path(shot.sliced_path).is_file()
        clip_probe = probe_video(Path(shot.sliced_path))
        # Must preserve master 1080x1920 resolution, never downscaled proxy resolution
        assert clip_probe.width == 1080
        assert clip_probe.height == 1920
        assert clip_probe.has_audio is True
        assert clip_probe.audio_sample_rate == 48000
