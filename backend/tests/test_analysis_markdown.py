"""Synthetic fixtures for a tightly scoped Markdown fallback. No saved provider responses."""

import pytest

from app.integrations.analysis_markdown import parse_analysis_markdown

SEP = "\n\n---\n\n"


def example(count=2):
    # Each segment lasts 750 ms. The summary deliberately groups multiple shots.
    duration = count * 750
    hook = min(3000, duration)
    opening = (
        f"### 开场钩子\uff080 - {hook} ms\uff09\n**概括**\uff1a风车转动  \n**依据**\uff1a叶片移动"
    )
    shots = [
        f"#### 镜头 {n + 1}\n"
        f"- **起止时间**\uff1a{750 * n} - {750 * (n + 1)} ms\uff08uncertain: false\uff09\n"
        f"- **Visual**\uff1a叶片 {n}\n"
        "- **Audio**\uff1a风声\n"
        "- **Rhythm**\uff1a平稳\n"
        '- **Dialogue**\uff1a""\n'
        "- **Subtitle**\uff1a“wind”\n"
        '- **Transition**\uff1a""\n'
        "- **Purpose**\uff1a展示转速\n"
        "- **Hypothesis**\uff1a动态可能引起关注"
        for n in range(count)
    ]
    summary = (
        "### 内容结构总结\n"
        f"时长 {duration / 1000:g} 秒。分段\uff08每镜 {750 / 1000:g} 秒\uff09\uff1a\n"
        f"1. **0 - {duration / 1000:g} 秒\uff08动作\uff09**\uff1a展示转动"
    )
    adaptation = (
        "### 借鉴与改编建议\n"
        "- **可借鉴结构**\uff1a先演示\n"
        "- **适用条件**\uff1a有风\n"
        "- **需调整之处**\uff1a\n"
        "  - 更新道具"
    )
    return SEP.join([opening, "### 逐镜分析\n\n" + SEP.join(shots), summary, adaptation])


@pytest.mark.parametrize("count", [1, 2, 60])
def test_variable_length_report_preserves_evidence_and_requires_review(count):
    source = example(count).replace("\n", "\r\n") + "\r\n"
    payload = parse_analysis_markdown(source)
    assert "风车转动" in payload["hook"] and "叶片移动" in payload["hook"]
    assert len(payload["shots"]) == count
    assert all(s["uncertain"] is True for s in payload["shots"])
    assert payload["shots"][0] == {
        "start_ms": 0,
        "end_ms": 750,
        "uncertain": True,
        "visual": "叶片 0",
        "audio": "风声",
        "rhythm": "平稳",
        "dialogue": "",
        "subtitle": "wind",
        "transition": "",
        "purpose": "展示转速",
        "hypothesis": "动态可能引起关注",
    }
    assert "展示转动" in payload["summary"]
    assert all(word in payload["adaptation"] for word in ("先演示", "有风", "更新道具"))


def test_summary_and_adaptation_lists_are_variable():
    source = example().replace(
        "0 - 1.5 秒\uff08动作\uff09",
        "0 - 0.75 秒\uff08静止\uff09**\uff1a等待\n2. **0.75 - 1.5 秒\uff08动作\uff09",
    )
    parsed = parse_analysis_markdown(source + "\n  - 重新布光")
    assert "等待" in parsed["summary"] and "重新布光" in parsed["adaptation"]


@pytest.mark.parametrize(
    "before,after",
    [
        ("**概括**", "**摘要**"),
        ("**依据**", "**概括**"),
        ("#### 镜头 2", "#### 镜头 1"),
        ("起止时间", "时间"),
        ("1500 ms\uff09", "1000 ms\uff09"),
        ("uncertain: false", "uncertain: null"),
        ("风声", '""'),
        ("风声", " " * 8),
        ("风声", "A" * 1200),
        ("叶片 0", "叶片 0\n- **Unknown**\uff1ax"),
        ("**Purpose**", "**Audio**"),
        ("wind", "wind\u0000"),
        ("1. **0", "2. **0"),
        ("1. **0", "1. **1"),
        ("1.5 秒\uff08动作\uff09", "1.4 秒\uff08动作\uff09"),
        ("有风", "有风**额外字段**"),
        ("更新道具", "更新道具\n  - 更新道具"),
        ("展示转动", "展示转动\n无关文字"),
    ],
)
def test_missing_duplicate_and_unknown_fields_are_rejected(before, after):
    source = example()
    assert before in source
    with pytest.raises(ValueError):
        parse_analysis_markdown(source.replace(before, after, 1))


def test_every_nonempty_line_is_required_for_one_shot():
    lines = example(1).splitlines()
    for i, line in enumerate(lines):
        if line:
            with pytest.raises(ValueError):
                parse_analysis_markdown("\n".join(lines[:i] + lines[i + 1 :]))


def test_rejects_extra_text_invalid_sizes_and_unknown_formats():
    source = example()
    for bad in (
        "",
        "{}",
        source + "\nextra",
        "extra\n" + source,
        source + SEP + source,
        example(61),
        "x" * 256001,
        source.replace("时长", "\uff08" * 900),
    ):
        with pytest.raises(ValueError):
            parse_analysis_markdown(bad)
