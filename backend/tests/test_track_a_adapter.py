import pytest
from pydantic import ValidationError

from app.integrations.track_a.adapter import Line, preflight


def sentence(**changes) -> Line:
    return Line.model_validate(
        {
            "start_ms": 0,
            "text": "Look at this.",
            "role": "钩子",
            "category_code": "SCN",
            "visual": "桌面全景",
            "technique": "展示",
            "evidence": "视觉",
            "why_effective": "开场可能有助于交代位置",
            **changes,
        }
    )


def test_cover_lead_and_tail_with_exact_milliseconds():
    lines = [sentence(), sentence(start_ms=1001, role="CTA", category_code="CTA")]
    ready = preflight("demo", 2001, lines, [("SCN", 751), ("CTA", 750)])
    assert ready.code == 0
    assert [(s.start_ms, s.end_ms) for s in ready.segments] == [(0, 1001), (1001, 2001)]
    assert ready.segments[0].need_ms == 751
    assert ready.segments[0].why_effective == lines[0].why_effective
    short = preflight("demo", 2001, lines, [("SCN", 750), ("CTA", 750)])
    assert short.code == 3
    assert short.segments[0].candidates == 0
    assert short.segments[0].longest_ms == 750
    assert short.segments[1].mix_ok


def test_empty_eligible_pool_does_not_discard_attribution():
    result = preflight("demo", 1000, [sentence()], [])
    assert result.code == 3 and result.segments[0].reason
    assert result.segments[0].text == "Look at this."


def test_substitution_is_explicit():
    line = sentence(role="CTA", category_code="CTA")
    checked = preflight(
        "demo", 1000, [line], [("SCN", 1000), ("SET", 800)], {"CTA": ["SET", "SCN"]}
    )
    assert checked.code == 0
    assert checked.segments[0].substitute == "SET"
    assert checked.segments[0].reason
    assert checked.segments[0].category_code == "CTA"


@pytest.mark.parametrize("starts", [[1], [0, 0], [0, 1000], [0, 800, 500]])
def test_invalid_timeline_stops_before_inventory(starts):
    with pytest.raises(ValueError):
        preflight("demo", 1000, [sentence(start_ms=t) for t in starts], [])


def test_no_untrusted_fields_or_empty_evidence():
    with pytest.raises(ValidationError):
        sentence(why_effective=" ")
    with pytest.raises(ValidationError):
        sentence(file_path="clip.mp4")
    with pytest.raises(ValueError):
        preflight("demo", 1000, [sentence()], [("SCN", 0)])
