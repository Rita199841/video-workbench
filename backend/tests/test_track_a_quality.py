"""Stored measurements and synthetic, in-memory G1 plans only."""

from uuid import UUID

import pytest

from app.integrations.track_a.adapter import Line, preflight
from app.integrations.track_a.quality import assess


def plan(categories=("SCN", "SET"), starts=(0, 350), *, duration=700, pool=None):
    lines = [
        Line(
            start_ms=start,
            text="Look here.",
            role="使用",
            category_code=category,
            visual="桌面",
            technique="展示",
            evidence="视觉",
            why_effective="便于对比",
        )
        for start, category in zip(starts, categories, strict=True)
    ]
    stock = pool or [(category, 1000) for category in categories]
    rows = preflight("sample", duration, lines, stock, {"CTA": ["STP"]}).segments
    shots = []
    durations = {}
    last = 0
    for row in rows:
        end = (row.end_ms * 30 + 500) // 1000
        key = str(UUID(int=row.slot))
        shots.append(
            dict(
                slot=row.slot,
                category_code=row.substitute or row.category_code,
                asset_version_id=key,
                start_ms=0,
                frames=end - last,
            )
        )
        durations[key] = 1000
        last = end
    return [s.model_dump() for s in rows], shots, [s["frames"] for s in shots], last, durations


def test_equal_totals_do_not_hide_wrong_cuts_or_shifted_plan():
    lines, shots, measured, total, durations = plan()
    assert (measured, total) == ([11, 10], 21)
    assert assess(lines, shots, measured, total, durations) == (True, [])
    assert not assess(lines, shots, measured, total + 1, durations)[0]
    shifted = [10, 11]
    assert not assess(lines, shots, shifted, total, durations)[0]
    shots[0]["frames"], shots[1]["frames"] = shifted
    assert not assess(lines, shots, shifted, total, durations)[0]


def test_both_time_and_quantized_frame_minimums_apply():
    lines, shots, measured, total, durations = plan()
    shots[0]["start_ms"] = 725  # 11 frames need 275 ms despite the 263 ms preflight.
    shots[1]["start_ms"] = 737  # 10 frames need 250 ms but the 263 ms preflight still applies.
    ok, prompts = assess(lines, shots, measured, total, durations)
    assert ok and any("慢放" in p for p in prompts)
    for shot in shots:
        shot["start_ms"] += 1
        assert not assess(lines, shots, measured, total, durations)[0]
        shot["start_ms"] -= 1


def test_prompts_are_advisory_only_for_permitted_substitutions():
    data = plan(("STP", "CTA"), pool=[("STP", 1000)])
    lines, shots, *_ = data
    shots[1]["asset_version_id"] = shots[0]["asset_version_id"]
    ok, prompts = assess(*data)
    assert ok
    for cue in ("全景", "替代", "同类", "重复"):
        assert any(cue in prompt for prompt in prompts)
    lines[0]["substitute"] = "SET"
    shots[0]["category_code"] = "SET"
    assert not assess(*data)[0]
    ok, prompts = assess(*plan(("BBY", "SCN")))
    assert ok and any("首段" in prompt for prompt in prompts)


def test_invalid_measurements_and_inconsistent_evidence_fail_closed():
    lines, shots, measured, total, durations = plan()
    for bad in (None, [], [11], [11, 10, 1], [11.0, 10], ["11", 10]):
        assert not assess(lines, shots, bad, total, durations)[0]
    assert not assess(lines, shots, measured, total, {})[0]
    assert not assess(lines, [None, shots[1]], measured, total, durations)[0]
    for key, value in (("slot", 2), ("need_ms", 0), ("mix_ok", False), ("end_ms", 351)):
        changed = [{**lines[0], key: value}, lines[1]]
        assert not assess(changed, shots, measured, total, durations)[0]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("slot", True),
        ("start_ms", -1),
        ("start_ms", 0.0),
        ("category_code", "CTA"),
        ("asset_version_id", []),
        ("asset_version_id", "bad"),
        ("asset_version_id", str(UUID(int=55))),
    ],
)
def test_corrupt_shot_metadata_is_blocking(key, value):
    data = plan()
    data[1][0][key] = value
    valid, issues = assess(*data)
    assert not valid and "第 1 段" in issues[0]
