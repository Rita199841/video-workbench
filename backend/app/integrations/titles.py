"""Offline CSV adapter and deterministic title rules for the partner v0.4 handoff."""

import csv
import io
import re
import unicodedata
from collections import defaultdict

_CANDIDATE = ("edit_id", "title_id", "title", "hook_family", "hashtags", "ref_title_id", "note")
_COLUMNS = {
    "history": (
        "title_id",
        "title",
        "hook_family",
        "category",
        "views",
        "ctr",
        "gmv",
        "orders",
        "source_video_id",
        "post_date",
        "hashtags",
        "creator",
        "product_id",
        "likes",
        "comments",
        "shares",
        "completion_rate",
    ),
    "patterns": (
        "pattern_id",
        "hook_family",
        "template",
        "example_title",
        "count",
        "avg_gmv",
        "note",
    ),
    "tags": ("tag", "category_code", "note"),
    "candidates": _CANDIDATE,
}
_REQUIRED = {
    "history": ("title_id",),
    "patterns": ("pattern_id", "hook_family", "template"),
    "tags": ("tag", "category_code"),
    "candidates": ("edit_id", "title_id"),
}
_COUNTS = {"views", "orders", "likes", "comments", "shares", "count"}
_MEASURES = {"ctr", "gmv", "completion_rate", "avg_gmv"}


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _convert(key: str, raw: str, line: int):
    value = raw.strip()
    limit = 128 if key.endswith("_id") or key == "tag" else 2000
    if len(raw) > limit:
        raise ValueError(f"第 {line} 行 {key} 超过 {limit} 字符")
    if key == "hashtags":
        tags = value.split()
        if any(len(tag) > 128 for tag in tags):
            raise ValueError(f"第 {line} 行单个标签超过 128 字符")
        return tags
    if key == "tag" and not re.fullmatch(r"#\w+", value):
        raise ValueError(f"第 {line} 行 tag 应为单个 #标签")
    if key in _COUNTS or key in _MEASURES:
        if not value:
            return None
        # Plain, unscaled numbers. Never turn a malformed cell or a missing GMV into zero.
        pattern = r"[0-9]{1,15}" if key in _COUNTS else r"[0-9]{1,15}(?:\.[0-9]{1,15})?"
        if not re.fullmatch(pattern, value):
            raise ValueError(f"第 {line} 行 {key} 需要非负数字或留空")
        return int(value) if key in _COUNTS else float(value)
    return value


def parse_csv(kind: str, content: str) -> list[dict]:
    """Validate the whole batch before any import. IDs are scoped to the source file."""
    if kind not in _COLUMNS:
        raise ValueError("未知标题库表格类型")
    if len(content.encode("utf-8")) > 4 * 1024 * 1024 or "\x00" in content:
        raise ValueError("CSV 超过 4 MiB 或含有 NUL 字符")
    maximum = 500 if kind in {"patterns", "tags"} else 5000
    fields = _COLUMNS[kind]
    required = _REQUIRED[kind]
    reader = csv.reader(io.StringIO(content.removeprefix("\ufeff"), newline=""), strict=True)
    rows = []
    seen = set()
    try:
        headers = tuple(next(reader, []))
        if (
            len(headers) != len(set(headers))
            or set(headers) - set(fields)
            or set(required) - set(headers)
            or (kind == "history" and "title" not in headers)
            or (kind == "candidates" and headers != _CANDIDATE)
        ):
            raise ValueError(f"CSV 表头不符。请核对 {','.join(fields)}")
        for cells in reader:
            if not cells:
                continue
            line = reader.line_num
            if len(rows) >= maximum:
                raise ValueError(f"一次最多导入 {maximum} 行")
            if len(cells) != len(headers):
                raise ValueError(f"第 {line} 行列数与表头不符")
            raw = dict(zip(headers, cells, strict=True))
            row = {key: _convert(key, raw.get(key, ""), line) for key in fields}
            for key in required:
                if not row[key]:
                    raise ValueError(f"第 {line} 行缺少 {key}")
            identity = (row["edit_id"], row["title_id"]) if kind == "candidates" else row[fields[0]]
            if identity in seen:
                raise ValueError(f"第 {line} 行编号或标签重复")
            seen.add(identity)
            rows.append(row)
    except csv.Error as exc:
        raise ValueError(f"第 {reader.line_num} 行 CSV 格式错误") from exc
    if not rows:
        raise ValueError("CSV 缺少数据行")
    return rows


def _safe_cell(value: str) -> str:
    # Quoting alone does not prevent spreadsheet formula execution.
    start = unicodedata.normalize("NFKC", value).lstrip().lstrip("\ufeff").lstrip()
    if start.startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def export_csv(rows: list[dict]) -> str:
    stream = io.StringIO(newline="")
    stream.write("\ufeff")
    writer = csv.writer(stream)
    writer.writerow(_CANDIDATE)
    for row in rows:
        data = {**row, "hashtags": " ".join(row["hashtags"])}
        writer.writerow([_safe_cell(data.get(key) or "") for key in _CANDIDATE])
    return stream.getvalue()


_STOP = set(
    "the and this that with from what your you for are was but will has our its these there "
    "have into they she his how when can all just more about one who make new why now".split()
)


def _keywords(text: str) -> set[str]:
    plain = normalize(text)
    words = set(re.findall("[a-z]{3,}", plain)) - _STOP
    for phrase in re.findall(r"[\u3400-\u9fff]{2,}", plain):
        words.update(phrase[i : i + 2] for i in range(len(phrase) - 1))
    return words


def match_titles(history: list[dict], evidence: list[str], limit: int = 5) -> list[dict]:
    """Rank project-filtered references by the best single segment, then GMV and views."""
    if limit <= 0:
        return []
    segments: dict[str, list[int]] = defaultdict(list)
    for i, text in enumerate(evidence):
        for word in _keywords(text):
            segments[word].append(i)

    ranked = []
    for row in history:
        if not row["title"]:
            continue
        hits: dict[int, list[str]] = defaultdict(list)
        for word in _keywords(row["title"]):
            for i in segments.get(word, ()):
                hits[i].append(word)
        best = max(hits, key=lambda i: (len(hits[i]), -i), default=None)
        words = sorted(hits[best]) if best is not None else []
        rank = (
            -len(words),
            -row["gmv"] if row["gmv"] is not None else 1,
            -row["views"] if row["views"] is not None else 1,
            row["title_id"],
            row["id"],
        )
        ranked.append((rank, row, words, best))
    ranked.sort(key=lambda item: item[0])

    # Within matches (then within fallbacks), first give each family one slot.
    matches = []
    seen = set()
    for matched in (True, False):
        families = set()
        for diversify in (True, False):
            for _, row, words, best in ranked:
                family = row["hook_family"]
                if bool(words) != matched or (diversify and family in families):
                    continue
                key = normalize(row["title"])
                if not key or key in seen:
                    continue
                seen.add(key)
                families.add(family)
                reason = (
                    f"命中关键词“{'、'.join(words[:5])[:80]}”。同分参考 GMV 与播放量"
                    if words
                    else "按历史表现补充。未命中关键词。请人工核对内容"
                )
                matches.append(
                    {
                        "reference_id": row["id"],
                        "title": row["title"],
                        "hook_family": family,
                        "hashtags": row["hashtags"][:8],
                        "reason": reason,
                        "evidence": evidence[best] if best is not None else "",
                    }
                )
                if len(matches) == limit:
                    return matches
    return matches


def format_issues(title: str, hashtags: list[str]) -> list[str]:
    issues = []
    if len(title.strip()) > 160 or not any(ch.isprintable() and not ch.isspace() for ch in title):
        issues.append("标题须为 1 至 160 个字符")
    if re.search(r"#\w+", normalize(title)):
        issues.append("请将标签与标题分开填写")
    if (
        not 3 <= len(hashtags) <= 8
        or any(not re.fullmatch(r"#\w{1,127}", tag) for tag in hashtags)
        or len(set(map(normalize, hashtags))) != len(hashtags)
    ):
        issues.append("请填写 3 至 8 个不同的 #标签")
    return issues


def _plain(text: str) -> str:
    return "".join(ch for ch in normalize(text) if ch.isalnum())


def blockers(title: str, hashtags: list[str], forbidden: list[str]) -> list[str]:
    """Conservative editorial checks. Neither old campaigns nor spoken words verify claims."""
    issues = format_issues(title, hashtags)
    content = normalize(" ".join([title, *hashtags]))
    compact = _plain(content)
    if any(term and term in compact for term in map(_plain, forbidden)):
        issues.append("含项目禁词。请改写")
    if re.search(
        r"restock|instock|soldout|stockisback|backonshelves|availableagain|limitedstock|lowstock"
        r"|补货|補貨|到货|到貨|上新|返场|有货|现货|库存|售罄|断货|补仓|补单|重新上架",
        compact,
    ):
        issues.append("补货或库存缺少依据。请改写")
    if re.search(
        r"[$€£¥]|[0-9]\s*(?:%|元|折|块|刀|usd|dollars?|off)"
        r"|价格|降价|低价|原价|半价|特价|优惠|折扣|打折|促销|免费|包邮|立减|仅售"
        r"|(?<![a-z])(?:price[sd]?|deals?|sale|bogo|usd|dollars?)(?![a-z])"
        r"|discount|coupon|half.off|save\s+\d|(?:only|just|under)\s*\d+\.\d+",
        content,
    ) or re.search(
        r"\d+(?:percent)?off|onsale|freeshipping|hotdeal|lowestprice|折扣|半价|价格", compact
    ):
        issues.append("价格或优惠缺少依据。请改写")
    if re.search(
        r"适配|适用|兼容|通用|规格|尺寸|英寸|厘米|毫升|盎司|千克"
        r"|(?<![a-z])(?:fits?|fitting|size[ds]?|compatible|universal|dimensions?)(?![a-z])"
        r"|\d[\s-]*(?:x|\u00d7|\*|in(?:ch(?:es)?)?|cm|mm|oz|ml|[\"″]|w|kg|lbs?|ft)(?![a-z])",
        content,
    ) or re.search(r"fitsall|fitsany|onesize|compatiblewith|playpensize|适配|兼容|尺寸", compact):
        issues.append("适配或规格缺少依据。请改写")
    return issues
