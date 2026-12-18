"""Table and inventory rules adapted from the upstream v0.4 toolkit (8c1b902).

Only viral_decode runs the CLI. All inputs here are explicit, already validated
snapshots. A positive preflight is a duration check, never permission to render.
"""

import csv
from decimal import ROUND_CEILING, Decimal
from html import escape
from pathlib import Path

ROLES = ["钩子", "铺垫", "背书", "对比", "使用", "CTA"]
EVIDENCE = ["视觉", "台词", "数据"]
LINES = ["mix_cut", "ai_replica", "image_text", "element_swap", "none"]
CTA_FALLBACK = {"CTA": ["STP", "BBY", "SET", "SCN"]}


def check_inventory(
    category: str,
    duration_ms: int,
    pool_ms: dict[str, list[int]],
    *,
    min_slow: float = 0.75,
    alt: dict[str, list[str]] | None = None,
) -> dict:
    """Check one shot. Always round the minimum usable footage up to a full millisecond."""
    if duration_ms <= 0 or not 0 < min_slow <= 1:
        raise ValueError("片段时长或慢放比例非法")
    minimum = Decimal(duration_ms) * Decimal(str(min_slow))
    need = int(minimum.to_integral_value(rounding=ROUND_CEILING))
    durations = pool_ms.get(category, [])
    longest = max(durations, default=0)
    candidates = sum(ms >= need for ms in durations)
    reason = ""
    substitute = None
    if not candidates:
        replacements = CTA_FALLBACK if alt is None else alt
        for other in replacements.get(category, []):
            if any(ms >= need for ms in pool_ms.get(other, [])):
                substitute = other
                reason = f"主类不足 → 用 {other} 替代"
                break
        else:
            reason = (
                f"每画面需 {need / 1000:g}s。{category} 最长 {longest / 1000:g}s。0 条够长"
                if durations
                else f"库内没有 {category} 类素材"
            )
    return {
        "need_ms": need,
        "longest_ms": longest,
        "candidates": candidates,
        "mix_ok": bool(candidates or substitute),
        "reason": reason,
        "substitute": substitute,
    }


def mix_check(
    segs: list[dict],
    pool: dict[str, list[float]],
    min_slow: float = 0.75,
    alt: dict[str, list[str]] | None = None,
) -> list[dict]:
    """Apply the preflight to v0.4 single-shot segments and return v0.4 CSV fields."""
    pool_ms = {
        category: [int(Decimal(str(d)) * 1000) for d in durations]
        for category, durations in pool.items()
    }
    rows = []
    for segment in segs:
        if segment.get("k_shots", 1) != 1:
            raise ValueError("只支持一段一画面")
        duration = round(segment["end"] * 1000) - round(segment["start"] * 1000)
        code = segment["category_code"]
        result = check_inventory(code, duration, pool_ms, min_slow=min_slow, alt=alt)
        rows.append(
            {
                "slot": segment["slot"],
                "category_code": code,
                "seg_dur": duration / 1000,
                "k_shots": 1,
                "shot_dur": duration / 1000,
                "need_dur": result["need_ms"] / 1000,
                "lib_max_dur": result["longest_ms"] / 1000 if pool.get(code) else "",
                "candidates": result["candidates"],
                "need_count": 1,
                "mix_ok": int(result["mix_ok"]),
                "reason": result["reason"],
            }
        )
    return rows


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _markdown(draft: dict, checks: list[dict], subtitles: list[dict]) -> str:
    """Human-readable companion to the unmodified structured fields."""

    def cell(value: object) -> str:
        return escape(" ".join(str(value).splitlines())).replace("|", "&#124;")

    blocked = [str(row["slot"]) for row in checks if not row["mix_ok"]]
    conclusion = "等待人工核对" if not blocked else "缺素材的段号为 " + "、".join(blocked)
    lines = [
        f"# 拆解 {cell(draft['source_id'])}",
        "",
        f"- 达人 {cell(draft['creator'])}",
        f"- 时长 {draft['duration']}s / 语种 {cell(draft['language'])}",
        f"- 数据状态 {draft['data_status']}",
        f"- 库存预检 {conclusion}",
        "",
        "## 结构总览",
        "",
        "| 段 | 时间 | 角色 | 分类 | 画面位 | 口播 |",
        "| ---: | --- | --- | --- | ---: | --- |",
    ]
    for row in draft["segments"]:
        lines.append(
            f"| {row['slot']} | {row['start']:.3f}-{row['end']:.3f} | {row['role']} | "
            f"{cell(row['category_code'])} | {row['k_shots']} | {cell(row['vo_text'])} |"
        )
    lines.extend(
        [
            "",
            "## 归因与效果假设",
            "",
            "| 段 | 手法 | 证据 | 可能有效的原因 |",
            "| ---: | --- | --- | --- |",
        ]
    )
    for row in draft["segments"]:
        lines.append(
            f"| {row['slot']} | {cell(row['technique'])} | {row['evidence']} | "
            f"{cell(row['why_effective'])} |"
        )
    lines.extend(
        [
            "",
            "## 库存预检",
            "",
            "| 段 | 分类 | 最低时长 | 原类候选 | 预检 | 原因 |",
            "| ---: | --- | ---: | ---: | --- | --- |",
        ]
    )
    for row in checks:
        lines.append(
            f"| {row['slot']} | {cell(row['category_code'])} | {row['need_dur']}s | "
            f"{row['candidates']} | {'待确认' if row['mix_ok'] else '缺料'} | "
            f"{cell(row['reason'])} |"
        )
    if card := draft.get("card"):
        lines.extend(["", "## 复刻卡", "", "| 字段 | 值 |", "| --- | --- |"])
        lines.extend(f"| {cell(k)} | {cell(v)} |" for k, v in card.items())
    lines.extend(["", "## 口播逐句", ""])
    for row in subtitles:
        lines.append(f"- {row['start']:.3f}-{row['end']:.3f}s {cell(row['text'])}")
    return "\n".join(lines) + "\n"


def write_tables(output: Path, draft: dict, sentences: list[dict], checks: list[dict]) -> None:
    """Write the v0.4 contract into a fresh staging directory only."""
    sid = draft["source_id"]
    subtitles = []
    for sentence in sentences:
        duration = sentence["end"] - sentence["start"]
        subtitles.append(
            {
                "source_id": sid,
                "line_no": sentence["no"],
                "start": sentence["start"],
                "end": sentence["end"],
                "text": sentence["text"],
                "words_per_sec": f"{len(sentence['text'].split()) / duration:.2f}",
            }
        )

    decode, attribution = [], []
    for row in draft["segments"]:
        decode.append(
            {
                "source_id": sid,
                "slot": row["slot"],
                "start": f"{row['start']:.3f}",
                "end": f"{row['end']:.3f}",
                "dur": f"{row['end'] - row['start']:.3f}",
                **{k: row[k] for k in ("role", "category_code", "vo_text", "visual", "k_shots")},
            }
        )
        attribution.append(
            {
                "source_id": sid,
                **{k: row[k] for k in ("slot", "role", "technique", "evidence", "why_effective")},
            }
        )

    _write_csv(output / "subtitle.csv", subtitles)
    _write_csv(output / "decode.csv", decode)
    _write_csv(output / "attribution.csv", attribution)
    _write_csv(output / "mix_check.csv", checks)
    if card := draft.get("card"):
        _write_csv(output / "card_row.csv", [card])
    (output / "decode.md").write_text(_markdown(draft, checks, subtitles), encoding="utf-8")
