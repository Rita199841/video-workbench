"""Offline CSV adapter and deterministic title rules for the partner v0.4 handoff."""

import csv
import io
import re
import unicodedata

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


_UNSAFE = re.compile(
    r"//|\bwww\.|\bdata:\s*[\w.+-]+/|;base64,|@[\w.-]"
    r"|(?<!\w)/(?=\S)|(?:~|[a-z]:|\.{1,2})[/\\]|\\\\"
    r"|\b(?:bearer\s+|sk-[\w-]{12,}|(?:api[_-]?key|password|token)\s*[:=])"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|[\ud800-\udfff]",
    re.I,
)


def unsafe_text(value: str) -> bool:
    """Reject common paths, account names, links or tokens at text handoff boundaries."""
    return bool(_UNSAFE.search(unicodedata.normalize("NFKC", value).replace("\u200d", "")))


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
    """PR-5 callers without project evidence use the shared ranking policy."""
    from .title_ranking import rank_history

    return rank_history(history, evidence, [], "", {}, limit)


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
    return format_issues(title, hashtags) + fact_issues(" ".join([title, *hashtags]), forbidden)


def fact_issues(text: str, forbidden: list[str]) -> list[str]:
    """Apply the same claim gates to source fragments, templates, and final copy."""
    issues = []
    content = normalize(text)
    compact = _plain(content)
    if any(term and term in compact for term in map(_plain, forbidden)):
        issues.append("含项目禁词。请改写")
    if re.search(
        r"restock|instock|soldout|stockisback|backonshelves|availableagain|limitedstock|lowstock"
        r"|only\d+left|while(?:stocks?|supplies)last|runningout|almostgone|sellingout"
        r"|sell(?:s)?out|newarrival|lastchance|outofstock|stockavailable|available(?:now|today)"
        r"|限量|仅剩|抢完|即将售完|补货|補貨|到货|到貨|上新|返场|有货|现货|库存|售罄|断货|补仓|补单|重新上架",
        compact,
    ):
        issues.append("补货或库存缺少依据。请改写")
    if re.search(
        r"[$€£¥]|[0-9]\s*(?:%|元|折|块|刀|usd|dollars?|off)"
        r"|[一二两三四五六七八九十]\s*折(?!叠|页|扇|纸|痕|弯|返)"
        r"|价格|降价|低价|原价|半价|特价|优惠|折扣|打折|促销|免费|包邮|立减|仅售"
        r"|(?<![a-z])(?:price[sd]?|deals?|sale|bogo|usd|dollars?)(?![a-z])"
        r"|买一送一|免邮|满减|限时|秒杀|清仓|特惠|优惠券|领券|立省|(?:只要|到手|仅需)\s*\d"
        r"|promo(?:code)?|clearance|savings|\bfree\b|discount|coupon|half.off|save\s+\d|(?:only|just|under)\s*\d+\.\d+",
        content,
    ) or re.search(
        r"\d+(?:percent)?off|onsale|freeshipping|hotdeal|lowestprice|折扣|半价|价格", compact
    ):
        issues.append("价格或优惠缺少依据。请改写")
    if re.search(
        r"适合所有|适合任何|适配|适用|兼容|通用|规格|尺寸|英寸|厘米|毫升|盎司|千克"
        r"|(?<![a-z])(?:fits?|fitting|size[ds]?|compatible|universal|dimensions?)(?![a-z])"
        r"|[零一二三四五六七八九十百两\d]+\s*(?:档|升|层|瓦|米|公分|毫升|小时|公斤|斤|度)"
        r"|\d[\s-]*(?:levels?|lit(?:er|re)s?|gallons?|watts?|hours?|hrs?|mah|volts?|grams?|inches)\b"
        r"|\d[\s-]*(?:x|\u00d7|\*|in(?:ch(?:es)?)?|cm|mm|oz|ml|[\"″]|w|kg|lbs?|ft)(?![a-z])",
        content,
    ) or re.search(r"fitsall|fitsany|onesize|compatiblewith|playpensize|适配|兼容|尺寸", compact):
        issues.append("适配或规格缺少依据。请改写")
    if re.search(
        r"治愈|治好|治疗|预防|治近视|改善视力|视力保护|保护视力|护眼|不伤眼|缓解|消除疲劳|"
        r"助眠|改善睡眠|安眠|杀菌|抑菌|抗菌|排毒|减肥|消炎|止痛|防病|包治|疗效|无毒|"
        r"绝对|百分百|永久|保证|零风险|防漏|防滑|最[佳好]|第一名|亲测|回购|用过|"
        r"\b(?:cures?|heals?|treats?|prevents?|relieves?|guarantee\w*|clinically|"
        r"proven|medically|safe(?:st)?|best|perfect|leakproof|antibacterial|miracle|"
        r"doctor.recommended|improve[sd]?|eliminate[sd]?|reduce[sd]?|protects?)\b",
        content,
    ) or re.search(
        r"eyecare|eyesafe|eyestrain|protectsyour|painfree|painrelief|weightloss|"
        r"leakproof|nonslip|slipproof|no(?:more)?leaks|antibacterial|guaranteed|better(?:sleep|vision)",
        compact,
    ):
        issues.append("功效或保证性说法缺少依据。请改写")
    return issues
