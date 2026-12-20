"""Select disjoint cohorts from the latest observations, without inferring sales."""

import re
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from itertools import groupby
from operator import itemgetter

from pydantic import AnyHttpUrl, ValidationError

from app.daily_config import PoolPolicy

SHANGHAI = timezone(timedelta(hours=8))
SCALES = {"k": 1000, "m": 1000000, "b": 1000000000, "万": 10000, "亿": 100000000}


def _count(raw):
    value = str(raw).lower().strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?[kmb万亿]?", value):
        return None
    scale = SCALES.get(value[-1:], 1)
    try:
        n = Decimal((value[:-1] if scale != 1 else value).replace(",", "")) * scale
        return int(n) if n <= 10**16 and n == int(n) else None
    except (InvalidOperation, OverflowError, ValueError):
        return None


def _time(raw):
    try:
        s = str(raw)
        if re.fullmatch(r"[0-9]{10}|[0-9]{13}", s):
            return datetime.fromtimestamp(int(s) / (1000 if len(s) == 13 else 1), UTC)
        stamp = datetime.fromisoformat(s.replace("/", "-"))
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=SHANGHAI)).astimezone(UTC)
    except (OSError, ValueError, OverflowError):
        return None


def _identity(item):
    vid = str(item.get("video_id") or "")
    if not re.fullmatch(r"[0-9]{1,32}", vid):
        return None
    link = (
        item.get("source_url")
        or item.get("video_url")
        or f"https://www.tiktok.com/share/video/{vid}"
    )
    try:
        url = AnyHttpUrl(link)
    except ValidationError:
        return None
    if url.username or url.password or len(str(url)) > 2083:
        return None
    return vid, str(url)


def _percentiles(rows, field):
    ordered = sorted(rows, key=itemgetter(field))
    start = 0
    for _, values in groupby(ordered, itemgetter(field)):
        tied = list(values)
        percentile = (start + (len(tied) - 1) / 2) / (len(rows) - 1) if len(rows) > 1 else 0.5
        for row in tied:
            row[field + "_percentile"] = percentile
        start += len(tied)


def _describe(row, item, day, observed, policy):
    stamp = _time(item.get("publish_time") or item.get("published_at"))
    published = stamp.astimezone(SHANGHAI).date() if stamp else None
    row["published_at"] = published.isoformat() if published else None
    for key, names in {
        "category": ("category", "category_name"),
        "creator": ("author_name", "creator", "author_id"),
    }.items():
        value = next((item[k] for k in names if item.get(k)), None)
        if (
            isinstance(value, str)
            and value.isprintable()
            and len(value) <= 128
            and "://" not in value
            and "key=" not in value.lower()
        ):
            row[key] = value
    counts = {"views": "播放量", "likes": "点赞数", "comments": "评论数", "shares": "分享数"}
    missing = []
    for name, label in counts.items():
        raw = item.get(name, item.get("review_count") if name == "comments" else None)
        row[name] = _count(raw)
        if row[name] is None:
            missing.append(label + "缺失或无效")
    for field in (
        "author_recent_30day_fans_growth",
        "author_recent_30day_like_count",
        "author_recent_30day_video_count",
    ):
        if field in item:
            row[field] = _count(item[field])
    if not published:
        return "发布日期缺失或无效"
    age = (observed.astimezone(SHANGHAI).date() - published).days
    if age < 0 or published > day:
        return "发布日期晚于采集日"
    reasons = []
    if (day - published).days >= policy.published_within_days:
        reasons.append("超出时间窗口")
    views = row["views"]
    if views is not None:
        row["views_per_day"] = views / max(age, 1)
        if views == 0 or views < policy.min_views:
            reasons.append("播放不足")
        if views and not missing:
            row["engagement_rate"] = (row["likes"] + row["comments"] + row["shares"]) / views
            row["share_rate"] = row["shares"] / views
    return "、".join(reasons + missing)


def normalize_and_score(
    records: list[dict], today: date | None = None, policy: PoolPolicy | None = None
) -> list[dict]:
    policy = policy or PoolPolicy()
    today = today or datetime.now(SHANGHAI).date()
    default = datetime.combine(today, datetime.min.time(), SHANGHAI).astimezone(UTC)
    latest = {}
    for item in records:
        identity = _identity(item) if isinstance(item, dict) else None
        if not identity:
            continue
        vid, url = identity
        raw = item.get("observed_at", item.get("retrieved_at", item.get("time")))
        observed = _time(raw) if raw is not None else default
        if vid not in latest or (observed and (not latest[vid][0] or observed >= latest[vid][0])):
            latest[vid] = (observed, item, url)
    rows = []
    peers = []
    for vid, (observed, item, url) in latest.items():
        row = dict(
            video_id=vid,
            source_url=url,
            observed_at=observed.isoformat() if observed else None,
            pool="excluded",
            rank=None,
            score=None,
            viral_score=None,
            viral_rank=None,
            engagement_rate=None,
            views_per_day=None,
            share_rate=None,
        )
        row["reason"] = (
            _describe(row, item, today, observed or default, policy) if observed else "观测时间无效"
        )
        if not row["reason"]:
            peers.append(row)
        rows.append(row)
    weights = policy.weights.model_dump()
    for field in weights:
        _percentiles(peers, field)
    for row in peers:
        row["score"] = row["viral_score"] = round(
            100 * sum(w * row[k + "_percentile"] for k, w in weights.items()), 8
        )
    main = sorted(
        (r for r in peers if r["engagement_rate"] >= policy.min_engagement_rate),
        key=lambda r: (-r["score"], -r["engagement_rate"], -r["views"], r["video_id"]),
    )
    for i, r in enumerate(main[: policy.ranked_candidates], 1):
        r.update(pool="ranked", rank=i, reason="互动率达标。按综合分入选")
    others = sorted(
        (r for r in peers if r["pool"] == "excluded"),
        key=lambda r: (-r["views"], -r["engagement_rate"], r["video_id"]),
    )
    for i, r in enumerate(others, 1):
        reason = (
            "互动率低于主榜门槛"
            if r["engagement_rate"] < policy.min_engagement_rate
            else "超出主榜名额"
        )
        if i <= policy.high_view_supplement:
            r.update(pool="high_views", rank=i, reason=reason + "。按播放量补充")
        else:
            r["reason"] = reason + "。超出补充名额"
    order = {"ranked": 0, "high_views": 1, "excluded": 2}
    rows.sort(key=lambda r: (order[r["pool"]], r["rank"] or 0, r["video_id"]))
    for i, r in enumerate(rows, 1):
        if r["rank"]:
            r["viral_rank"] = i
    return rows
