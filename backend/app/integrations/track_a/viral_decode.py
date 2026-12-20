"""Offline request/build entry point adapted from the upstream v0.4 toolkit (8c1b902).

Build exits 0 for G1 review, 3 for a shortage with retained evidence, or 2 for
invalid inputs. No network, model invocation, rendering or publication.
"""

import argparse
import csv
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__:
    from . import build_tables as tables
else:
    import build_tables as tables

JUDGEMENTS = ("role", "category_code", "visual", "technique", "evidence", "why_effective")
TIMELINE = ("slot", "start", "end", "vo_text", "k_shots")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name} 第 {exc.lineno} 行 JSON 格式错误") from exc


def _write_json(path: Path, data: dict) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text + "\n")


def _require(condition: bool, field: str, reason: str) -> None:
    if not condition:
        raise ValueError(f"{field} {reason}")


def _number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _source_info(args: argparse.Namespace) -> tuple[str, float]:
    src = args.src.resolve()
    pointer_file = src.parent / "00_source/source.json"
    if src.name == "01_decode" and pointer_file.is_file():
        pointer = _read_json(pointer_file)
        _require(isinstance(pointer, dict), "source.json", "需要原片指针对象")
        sid = src.parent.name
        _require(pointer.get("source_id") == sid, "source_id", "工作区编号不一致")
        _require(
            args.source_id is None and args.duration is None,
            "source.json",
            "有原片指针时不接受手填编号或片长",
        )
        _require(_nonempty(pointer.get("path")), "source.path", "需要原片路径")
        video = Path(pointer["path"])
        _require(video.is_absolute() and video.is_file(), "source.path", "需要本地原片绝对路径")
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video),
            ],
            text=True,
            capture_output=True,
            timeout=15,
        )
        _require(probe.returncode == 0, "ffprobe", "读取原片时长失败")
        duration = float(probe.stdout)
    else:
        sid, duration = args.source_id, args.duration
        _require(_nonempty(sid), "--source-id", "需指定离线原片编号")
    _require(_number(duration) and duration >= 0.001, "duration", "需要实测正数秒值")
    return sid, round(duration, 3)


def _sentences(rows: list[dict], duration: float) -> list[dict]:
    _require(isinstance(rows, list) and rows, "sentences", "句界表不能为空")
    sentences = []
    for i, row in enumerate(rows, 1):
        field = f"sentence {i}"
        _require(isinstance(row, dict), field, "需要句子对象")
        start, end = row.get("start"), row.get("end")
        _require(type(row.get("no")) is int and row["no"] == i, field, "句子编号须连续递增")
        _require(
            _number(start) and _number(end) and 0 <= start < end <= duration + 0.20,
            field,
            "请核对原片时长和句界",
        )
        start, end = round(start, 3), round(end, 3)
        _require(
            start < duration and start < end and (not sentences or start >= sentences[-1]["end"]),
            field,
            "句界乱序、重叠或超出可用时长",
        )
        _require(_nonempty(row.get("text")), field, "口播不能为空")
        sentences.append({"no": i, "start": start, "end": end, "text": row["text"].strip()})
    return sentences


def _categories(path: Path) -> dict[str, str]:
    categories = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream, strict=True), 2):
            code = (row.get("category_code") or "").strip()
            _require(
                bool(code) and code not in categories, f"category_map 第 {i} 行", "分类码空或重复"
            )
            categories[code] = (row.get("category_cn") or "").strip()
    _require(categories, "category_map", "没有可用分类码")
    return categories


def _inventory(path: Path, categories: dict[str, str]) -> dict[str, list[float]]:
    pool = {code: [] for code in categories}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream, strict=True), 2):
            field = f"库存第 {i} 行"
            code = (row.get("category_code") or "").strip()
            _require(code in categories, field, "请核对分类词表和索引版本")
            try:
                seconds = float(row.get("duration_seconds") or "")
            except ValueError as exc:
                raise ValueError(f"{field} duration_seconds 需要正数") from exc
            _require(math.isfinite(seconds) and seconds > 0, field, "时长需要有限正数")
            pool[code].append(seconds)
    _require(any(pool.values()), "库存", "索引为空")
    return pool


def _request(args: argparse.Namespace) -> tuple[dict, dict[str, list[float]]]:
    sid, duration = _source_info(args)
    src = args.src
    if not any((src / f).is_file() for f in ("audio.json", "audio.srt")):
        raise ValueError("证据目录缺少 audio.json 或 audio.srt")
    sentences = _sentences(_read_json(src / "sentences.json"), duration)
    categories = _categories(args.category_map)
    request = {
        "source_id": sid,
        "duration": duration,
        "sentences": sentences,
        "categories": categories,
        "roles": tables.ROLES,
        "evidence": tables.EVIDENCE,
        "sheets": [f for f in ("sheet.jpg", "hook_sheet.jpg") if (src / f).is_file()],
    }
    pool = {}
    if args.asset_index:
        pool = _inventory(args.asset_index, categories)
        request["inventory"] = {
            code: {"count": len(durations), "max_seconds": max(durations, default=0.0)}
            for code, durations in pool.items()
        }
    return request, pool


def _start_sentence(
    row: dict, slot: int, compact: bool, sentences: list[dict], start: float
) -> int:
    field = f"slot {slot}"
    _require(("start_sentence" in row) == compact, field, "两种分段格式不能混用")
    if compact:
        conflicts = sorted(set(row).intersection(TIMELINE))
        _require(not conflicts, field, f"首句模式不允许指定 {conflicts}")
        index = row["start_sentence"]
        _require(
            type(index) is int and 1 <= index <= len(sentences),
            field,
            "start_sentence 需要有效的句子编号",
        )
        return index

    _require(type(row.get("slot")) is int and row["slot"] == slot, field, "段号不连续")
    _require(type(row.get("k_shots")) is int and row["k_shots"] == 1, field, "只支持一段一画面")
    st, en = row.get("start"), row.get("end")
    _require(_number(st) and _number(en) and 0 <= st < en, field, "时间非法")
    _require(st == start, field, "从零开始连续覆盖")
    if slot == 1:
        return 1
    nearest = min(sentences, key=lambda s: abs(s["start"] - st))
    _require(abs(nearest["start"] - st) <= 0.20, field, "起点不在句边界上")
    return nearest["no"]


def to_draft(result: dict, req: dict) -> dict:
    """Rebuild dialogue and timing from the request. Never trust a rewritten timeline."""
    _require(isinstance(result, dict), "result", "需要结构化拆解对象")
    sid, duration = req["source_id"], req["duration"]
    _require(_nonempty(sid) and result.get("source_id") == sid, "source_id", "原片不匹配")
    reported = result.get("duration")
    _require(
        _number(duration)
        and duration >= 0.001
        and _number(reported)
        and reported > 0
        and reported in (duration, round(duration, 2)),
        "duration",
        "片长与原片不一致",
    )
    for key in ("creator", "language"):
        _require(_nonempty(result.get(key)), key, "必填文本")
    _require(
        result.get("data_status") in ("measured", "unmeasured"),
        "data_status",
        "需要 measured 或 unmeasured",
    )
    card = result.get("card")
    if card is not None:
        _require(
            isinstance(card, dict) and _nonempty(card.get("card_id")), "card", "需要复刻卡编号"
        )
        _require(card.get("source_id", sid) == sid, "card.source_id", "原片不匹配")
        if card.get("producible_by"):
            lines = str(card["producible_by"]).split(";")
            _require(
                all(not s.strip() or s.strip() in tables.LINES for s in lines), "card", "未知产线"
            )
        if reported != duration and card.get("duration_baseline") == reported:
            card = dict(card, duration_baseline=duration)

    sentences = _sentences(req["sentences"], duration)
    rows = result.get("segments")
    _require(
        isinstance(rows, list) and rows and all(isinstance(s, dict) for s in rows),
        "segments",
        "需要非空的叙事段数组",
    )
    compact = "start_sentence" in rows[0]
    indices, segments = [], []
    for slot, row in enumerate(rows, 1):
        field = f"slot {slot}"
        previous = segments[-1]["end"] if segments and not compact else 0
        index = _start_sentence(row, slot, compact, sentences, previous)
        _require(
            index > indices[-1] if indices else index == 1, field, "start_sentence 首句从 1 递增"
        )
        indices.append(index)
        seg = {k: row.get(k) for k in JUDGEMENTS}
        if not compact:
            seg.update({k: row.get(k) for k in TIMELINE})
        if seg["role"] in ("Hook", "hook", "HOOK"):
            seg["role"] = "钩子"
        for key in JUDGEMENTS:
            _require(_nonempty(seg[key]), f"{field} {key}", "必填文本")
        _require(seg["role"] in tables.ROLES, field, "role 非法")
        _require(seg["category_code"] in req["categories"], field, "category_code 未登记")
        _require(seg["evidence"] in tables.EVIDENCE, field, "evidence 非法")
        segments.append(seg)

    for i, (seg, first) in enumerate(zip(segments, indices, strict=True)):
        stop = indices[i + 1] - 1 if i + 1 < len(indices) else len(sentences)
        original = " ".join(s["text"] for s in sentences[first - 1 : stop])
        if compact:
            seg.update(
                slot=i + 1,
                start=sentences[first - 1]["start"] if i else 0.0,
                end=sentences[stop]["start"] if stop < len(sentences) else duration,
                vo_text=original,
                k_shots=1,
            )
        else:
            _require(seg["vo_text"] == original, f"slot {i + 1}", "与句界表原文不一致")

    # Legacy exports sometimes rounded duration to centiseconds.
    last = segments[-1]
    _require(
        last["end"] in (duration, reported) and last["start"] < duration,
        "末段 end",
        "必须覆盖原片尾音",
    )
    last["end"] = duration
    draft = {k: result[k] for k in ("source_id", "creator", "language", "data_status")}
    draft.update(duration=duration, segments=segments)
    if card:
        draft["card"] = card
    return draft


def _build(args: argparse.Namespace, req: dict, pool: dict[str, list[float]]) -> int:
    out = args.out
    if out.exists() or out.is_symlink():
        raise ValueError("输出位置已存在。请另选试验目录")
    draft = to_draft(_read_json(args.input), req)
    checks = tables.mix_check(
        draft["segments"], pool, 0.75, _read_json(args.fallback_map) if args.fallback_map else {}
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".viral-") as tmp:
        stage = Path(tmp)
        _write_json(stage / "decode_draft.json", draft)
        tables.write_tables(stage, draft, req["sentences"], checks)
        stage.rename(out)
    blocked = [str(row["slot"]) for row in checks if not row["mix_ok"]]
    if blocked:
        print(f"[BLOCKED] 库存不足 slot {', '.join(blocked)}。见 mix_check.csv", file=sys.stderr)
        return 3
    print(f"[OK] {len(checks)} 段通过库存预检。待人工核对")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("request", "build"))
    parser.add_argument("--src", type=Path, required=True)
    parser.add_argument("--source-id", help="离线原片编号")
    parser.add_argument("--duration", type=float, help="离线实测片长(秒)")
    parser.add_argument("--category-map", type=Path, required=True)
    parser.add_argument("--input", type=Path, help="分析结果 JSON")
    parser.add_argument("--asset-index", type=Path, help="库存索引。build 必填")
    parser.add_argument("--out", type=Path, required=True, help="request 新文件或 build 新目录")
    parser.add_argument("--fallback-map", type=Path)
    args = parser.parse_args()
    if args.action == "build" and not (args.input and args.asset_index):
        parser.error("build 需要 --input 和 --asset-index")
    try:
        req, pool = _request(args)
        if args.action == "request":
            args.out.parent.mkdir(parents=True, exist_ok=True)
            _write_json(args.out, req)
            print("[OK] 已生成分析请求")
            return 0
        return _build(args, req, pool)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        OverflowError,
        csv.Error,
        subprocess.TimeoutExpired,
    ) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
