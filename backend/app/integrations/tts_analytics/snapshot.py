"""Parse offline list + optional detail captures. No URLs, credentials or raw JSON persisted."""

import json
import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256

MAX_BYTES = 10 * 1024 * 1024
SCOPE = "仅已载入且符合筛选的视频，按视频计，非全店汇总"  # noqa: RUF001
COUNTS = (
    "views",
    "likes",
    "comments",
    "shares",
    "product_impressions",
    "product_clicks",
    "sku_orders",
    "items_sold",
)
MONEY = ("gmv", "indirect_gmv", "attributed_gmv", "gpm")
RATES = ("ctr", "ctor", "video_finish_rate", "engagement_rate")


def number(value):
    if isinstance(value, bool) or len(str(value)) > 128:
        raise ValueError("指标格式错误")
    n = Decimal(str(value))
    if not n.is_finite() or n < 0 or abs(n.as_tuple().exponent) > 128:
        raise ValueError("指标须为有限非负数且精度有效")
    return n


def count(value, limit=2**63 - 1):
    if value is None:
        return None
    n = number(value)
    if n > limit or n != n.to_integral_value():
        raise ValueError("计数超出范围或不是整数")
    return int(n)


def identifier(value):
    if not isinstance(value, (str, int)) or not re.fullmatch(r"[0-9]{1,32}", str(value)):
        raise ValueError("视频、商品和达人 ID 须为数字字符串")
    return str(value)


def label(value, limit=4096):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError("快照文本无效或超过长度限制")
    value.encode("utf-8")
    return value


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 字段重复")
    return result


def _constant(_):
    raise ValueError("不允许非有限数值")


def _details(data, ids, start, end, money):
    details = data.get("details")
    requested = {identifier(x) for x in data.get("detail_requested_ids", list(ids)[:1])}
    if not requested.issubset(ids):
        raise ValueError("详情请求不属于本批次")
    failed = data.get("detail_error") or (details and details.get("error"))
    default = "failed" if failed else ("unknown" if details is None else "empty")
    states = {vid: default if vid in requested else "not_requested" for vid in ids}
    if details is None or (failed and "videos" not in details):
        return states
    seen = set()
    if not isinstance(details["videos"], list):
        raise ValueError("详情缺少视频列表")
    for item in details["videos"]:
        vid = identifier(item["video_id"])
        if vid not in ids or vid in seen or identifier(item.get("video", {}).get("id", vid)) != vid:
            raise ValueError("详情视频 ID 不匹配或重复")
        seen.add(vid)
        if item.get("error") and "performance" not in item:
            states[vid] = "failed"
            continue
        periods = item["performance"]["intervals"]
        if not isinstance(periods, list):
            raise ValueError("详情统计期格式错误")
        for entry in periods:
            a, b = date.fromisoformat(entry["start_date"]), date.fromisoformat(entry["end_date"])
            if not start <= a < b <= end:
                raise ValueError("详情统计期越界")
            overall = entry.get("sales", {}).get("overall", {})
            for k in MONEY:
                money(overall.get(k))
        states[vid] = "failed" if failed or item.get("error") else ("ok" if periods else "empty")
    return states


def _normalize(data, market, digest):
    dates, page = data["dates"], data["first_page"]
    start, end = (
        date.fromisoformat(dates["start_date_ge"]),
        date.fromisoformat(dates["end_date_lt"]),
    )
    if (
        start >= end
        or data.get("error")
        or page.get("error")
        or not isinstance(page["videos"], list)
    ):
        raise ValueError("统计期或列表响应无效")
    markets = {
        label(v, 16).strip().upper() for v in (market, data.get("market"), page.get("market")) if v
    }
    if len(markets) != 1 or not re.fullmatch(r"[A-Z0-9_-]+", next(iter(markets))):
        raise ValueError("请提供批次所属市场并确保与快照一致")
    currencies = set()

    def currency(code):
        if code is not None:
            if not re.fullmatch(r"[A-Za-z]{3,8}", code):
                raise ValueError("币种无效")
            currencies.add(code.upper())
        if len(currencies) > 1:
            raise ValueError("同一快照禁止混币")

    def money(value):
        if isinstance(value, dict):
            if "amount" not in value:
                raise ValueError("金额字段缺少 amount")
            currency(value.get("currency"))
            value = value.get("amount")
        return None if value is None else str(number(value))

    currency(data.get("currency"))
    currency(page.get("currency"))
    rows = {}
    for raw in page["videos"]:
        vid = identifier(raw["id"])
        if vid in rows:
            raise ValueError("列表视频 ID 重复")
        currency(raw.get("currency"))
        creator = raw.get("creator") or {}
        author = creator.get("creator_id")
        posted = label(raw.get("video_post_time"), 64)
        if posted:
            date.fromisoformat(posted[:10])
        row = dict(
            video_id=vid,
            video_title=label(raw.get("title")),
            publish_time=posted,
            author_id=identifier(author) if author is not None else None,
            author_name=label(creator.get("nick_name"), 256),
            category=label(raw.get("category") or raw.get("category_name"), 128),
            product_ids_json=list(
                dict.fromkeys(identifier(x["id"]) for x in raw.get("products") or [])
            ),
            duration=count(raw.get("duration"), 2**31 - 1),
            evidence_id=f"{digest}:{vid}",
        )
        row.update({key: count(raw.get(key)) for key in COUNTS})
        for key in ("new_followers", "v_to_l_clicks", "avg_customers"):
            count(raw.get(key))
        if raw.get("v_to_l_rate") is not None:
            number(raw["v_to_l_rate"])
        for key in MONEY:
            row[key + "_str"] = money(raw.get(key))
        for key in ("ctr", "ctor", "video_finish_rate"):
            val = raw.get(key, raw.get("click_through_rate") if key == "ctr" else None)
            row[key + "_str"] = None if val is None else str(number(val))
        actions = [row[k] for k in ("likes", "comments", "shares")]
        row["engagement_rate_str"] = (
            str(Decimal(sum(actions)) / row["views"])
            if row["views"] and None not in actions
            else None
        )
        rows[vid] = row
    states = _details(data, rows, start, end, money)
    for vid, status in states.items():
        rows[vid]["detail_status"] = status
    total = count(page.get("total_count"), 2**31 - 1)
    if total is not None and total < len(rows):
        raise ValueError("总数小于载入数")
    if not currencies:
        raise ValueError("缺少批次币种")
    return dict(
        market=markets.pop(),
        currency=currencies.pop(),
        timezone=label(
            data.get("timezone") or dates.get("timezone") or page.get("timezone") or "unknown", 64
        ),
        date_start=start,
        date_end=end,
        raw_sha256=digest,
        total_count=total,
        loaded_count=len(rows),
        has_more=bool(
            page.get("next_page_token") or page.get("has_more") or (total and total > len(rows))
        ),
        detail_status_json=dict(Counter(states.values())),
        summary_json={"source": "tts_official", "mode": "offline", "scope": SCOPE},
    ), list(rows.values())


def parse_snapshot(raw: str, market: str | None = None) -> tuple[dict, list[dict]]:
    try:
        content = raw.encode()
        if len(content) > MAX_BYTES:
            raise ValueError("快照超过 10 MiB")
        data = json.loads(
            content, parse_float=Decimal, parse_constant=_constant, object_pairs_hook=_unique
        )
        return _normalize(data, market, sha256(content).hexdigest())
    except (
        TypeError,
        KeyError,
        AttributeError,
        InvalidOperation,
        UnicodeError,
        OverflowError,
        RecursionError,
        json.JSONDecodeError,
    ) as exc:
        raise ValueError("快照格式错误。请检查 dates、first_page.videos、数值和详情字段。") from exc
