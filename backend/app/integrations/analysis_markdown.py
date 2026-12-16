"""Narrow fallback for one Markdown analysis format. Never infer missing evidence."""

import re
from decimal import Decimal

_COLON = "\N{FULLWIDTH COLON}"
_SECONDS = r"[0-9]{1,3}(?:\.[0-9]{1,3})?"
_FIELDS = (
    "Visual",
    "Audio",
    "Rhythm",
    "Dialogue",
    "Subtitle",
    "Transition",
    "Purpose",
    "Hypothesis",
)


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("Unrecognized analysis format")


def _text(line: str, prefix: str = "") -> str:
    _require(line.startswith(prefix))
    value = line[len(prefix) :].strip()
    markers = ("**", "###", "---", "~~~", "```")
    _require(bool(value) and not any(mark in value for mark in markers))
    if value.startswith(("“", '"')) or value.endswith(("”", '"')):
        _require((value[0], value[-1]) in {("“", "”"), ('"', '"')} and len(value) > 1)
        value = value[1:-1].strip()
    _require(bool(value))
    return value


def _shot(block: str, index: int) -> dict:
    header, timing, *fields = block.split("\n")
    _require(header == f"#### 镜头 {index}" and len(fields) == len(_FIELDS))
    span = re.fullmatch(
        rf"- \*\*起止时间\*\*{_COLON}([0-9]{{1,6}}) - ([0-9]{{1,6}}) ms"
        r"\uff08uncertain: (?:true|false)\uff09",
        timing,
    )
    if not span:
        raise ValueError("Missing shot interval")
    shot = {"start_ms": int(span[1]), "end_ms": int(span[2]), "uncertain": True}
    for name, line in zip(_FIELDS, fields, strict=True):
        prefix = f"- **{name}**{_COLON}"
        if name in {"Dialogue", "Subtitle", "Transition"} and line == prefix + '""':
            shot[name.lower()] = ""
        else:
            shot[name.lower()] = _text(line, prefix)
    return shot


def _summary(block: str, duration: int) -> str:
    header, intro, *steps = block.split("\n")
    _require(header == "### 内容结构总结" and 1 <= len(steps) <= 60)
    timing = re.fullmatch(rf"[^0-9*\uff08\uff09]+ ({_SECONDS}) 秒[^*]+{_COLON}", intro)
    if not timing:
        raise ValueError("Missing summary timing")
    _require(Decimal(timing[1]) * 1000 == duration)
    result = [_text(intro)]
    end = 0
    for index, line in enumerate(steps, 1):
        match = re.fullmatch(
            rf"{index}\. \*\*({_SECONDS}) - ({_SECONDS}) 秒\uff08([^*]+)\uff09\*\*{_COLON}(.+)",
            line,
        )
        if not match:
            raise ValueError("Missing summary segment")
        start, stop = (int(Decimal(x) * 1000) for x in match.group(1, 2))
        _require(start == end and stop > start)
        end = stop
        result.append(f"{match[1]} - {match[2]} 秒 {_text(match[3])}{_COLON}{_text(match[4])}")
    _require(end == duration)
    return "\n".join(result)


def parse_analysis_markdown(text: str) -> dict:
    """Decode the ordered sections. Caller validates Analysis and checks actual media duration."""
    _require(isinstance(text, str) and 0 < len(text) <= 256_000)
    lines = text.replace("\r\n", "\n").removesuffix("\n").split("\n")
    _require(all(len(line) <= 1100 and line.isprintable() for line in lines if line))
    opening, *blocks, summary, adaptation = "\n".join(lines).split("\n\n---\n\n")
    _require(1 <= len(blocks) <= 60 and blocks[0].startswith("### 逐镜分析\n\n"))
    header, hook, evidence = opening.split("\n")
    timing = re.fullmatch(r"### 开场钩子\uff080 - ([0-9]{1,4}) ms\uff09", header)
    if not timing:
        raise ValueError("Missing hook interval")
    blocks[0] = blocks[0].removeprefix("### 逐镜分析\n\n")
    shots = [_shot(block, i) for i, block in enumerate(blocks, 1)]
    duration = shots[-1]["end_ms"]
    hook_end = int(timing[1])
    _require(hook_end == min(3000, duration))
    title, structure, conditions, label, *changes = adaptation.split("\n")
    _require(
        title == "### 借鉴与改编建议" and label == f"- **需调整之处**{_COLON}" and bool(changes)
    )
    updates = [_text(item, "  - ") for item in changes]
    _require(len(set(updates)) == len(updates))
    ideas = [
        "可借鉴结构" + _COLON + _text(structure, f"- **可借鉴结构**{_COLON}"),
        "适用条件" + _COLON + _text(conditions, f"- **适用条件**{_COLON}"),
        "需调整之处" + _COLON,
        *("- " + item for item in updates),
    ]
    return {
        "hook": _text(hook, f"**概括**{_COLON}")
        + "\n依据"
        + _COLON
        + _text(evidence, f"**依据**{_COLON}"),
        "shots": shots,
        "summary": _summary(summary, duration),
        "adaptation": "\n".join(ideas),
    }
