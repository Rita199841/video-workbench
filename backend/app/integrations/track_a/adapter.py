"""Run the A-line rules in memory. No path, tool command or paid provider comes from the UI."""

from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import build_tables, viral_decode

ENGINE = "viral-decode/8c1b902+workbench.1"
Category = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z][A-Z0-9_]{0,15}$")
]
Text = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$"),
]


class Line(BaseModel):
    """An operator-provided sentence boundary and its attribution, never inferred from a URL."""

    model_config = ConfigDict(extra="forbid")
    start_ms: int = Field(strict=True, ge=0)
    text: Text
    role: Literal["钩子", "铺垫", "背书", "对比", "使用", "CTA"]
    category_code: Category
    visual: Text
    technique: Text
    evidence: Literal["视觉", "台词", "数据"]
    why_effective: Text


class Check(Line):
    match_source: Literal["exact", "fallback", "missing"] | None = None
    slot: int
    end_ms: int
    need_ms: int
    longest_ms: int
    candidates: int
    mix_ok: bool
    reason: str
    substitute: str | None


class Outcome(BaseModel):
    code: Literal[0, 3]
    segments: list[Check]


def preflight(
    source_id: str,
    duration_ms: int,
    lines: list[Line],
    inventory: list[tuple[str, int]],
    fallback_map: dict[str, list[str]] | None = None,
) -> Outcome:
    """Use trusted media durations and only the calling project's eligible inventory.

    Preserve the CLI's outcomes 0 / 3. Invalid evidence (CLI 2) raises ValueError.
    The editor enters one start sentence per segment, with the last end fixed to the MP4.
    """
    if not source_id.strip() or not lines or lines[0].start_ms != 0:
        raise ValueError("需要有效来源和从 0 毫秒开始的口播。")
    ends = [line.start_ms for line in lines[1:]] + [duration_ms]
    sentences = []
    segments = []
    for no, (line, end) in enumerate(zip(lines, ends, strict=True), 1):
        if line.start_ms >= end:
            raise ValueError("每段起点必须严格递增且小于参考视频时长。")
        sentences.append(
            {"no": no, "start": line.start_ms / 1000, "end": end / 1000, "text": line.text}
        )
        segments.append({"start_sentence": no, **line.model_dump(exclude={"start_ms", "text"})})

    pool = defaultdict(list)
    for category, milliseconds in inventory:
        if milliseconds <= 0:
            raise ValueError("库存时长无效。")
        pool[category].append(milliseconds)
    identity = {"source_id": source_id, "duration": duration_ms / 1000}
    request = {
        **identity,
        "sentences": sentences,
        "categories": set(pool) | {line.category_code for line in lines},
    }
    result = {
        **identity,
        "creator": "workbench",
        "language": "und",
        "data_status": "unmeasured",
        "segments": segments,
    }
    draft = viral_decode.to_draft(result, request)
    output = []
    for line, segment in zip(lines, draft["segments"], strict=True):
        end = round(segment["end"] * 1000)
        check = build_tables.check_inventory(
            segment["category_code"], end - line.start_ms, pool, alt=fallback_map
        )
        output.append(Check(**line.model_dump(), slot=segment["slot"], end_ms=end, **check))
    return Outcome(code=0 if all(row.mix_ok for row in output) else 3, segments=output)
