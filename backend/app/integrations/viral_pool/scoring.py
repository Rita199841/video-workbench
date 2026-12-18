"""Score only observed metrics. No traffic, shop or audience assumptions."""

import math
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, ValidationError

SHANGHAI = timezone(timedelta(hours=8))


def _number(raw):
    if isinstance(raw, bool) or raw is None:
        return None
    value = str(raw).lower().replace(",", "").strip()
    factor = {"k": 1000, "m": 1000000, "b": 1000000000, "万": 10000, "亿": 100000000}
    scale = factor.get(value[-1:], 1)
    try:
        n = float(value[:-1] if scale != 1 else value) * scale
        return n if math.isfinite(n) and 0 <= n <= 10**16 else None
    except (OverflowError, ValueError):
        return None


def _date(raw):
    try:
        s = str(raw)
        if re.fullmatch(r"\d{10}|\d{13}", s):
            return datetime.fromtimestamp(int(s) / (1000 if len(s) == 13 else 1), SHANGHAI).date()
        stamp = datetime.fromisoformat(s.replace("/", "-"))
        return stamp.astimezone(SHANGHAI).date() if stamp.tzinfo else stamp.date()
    except (OSError, ValueError, OverflowError):
        return None


def _identity(row):
    vid = str(row.get("video_id") or "").strip()
    link = row.get("video_url") or row.get("source_url") or row.get("url")
    if not link and re.fullmatch("[0-9]{1,32}", vid):
        handle = str(row.get("author_unique_id") or row.get("author_name") or "").lstrip("@")
        path = f"@{handle}/video" if re.fullmatch(r"[\w.]{1,64}", handle) else "share/video"
        link = f"https://www.tiktok.com/{path}/{vid}"
    try:
        url = AnyHttpUrl(link)
    except ValidationError:
        return None
    if url.username or url.password or len(str(url)) > 2083:
        return None
    path = urlsplit(str(url)).path
    match = re.search(r"/video/(\d+)", path)
    return (vid or (match[1] if match else str(url).split("#")[0])), str(url)


def _percentiles(rows, field):
    values = sorted((r[field], r["video_id"]) for r in rows if r[field] is not None)
    return {
        key: (i / (len(values) - 1) if len(values) > 1 else 1.0)
        for i, (_, key) in enumerate(values)
    }


def normalize_and_score(records: list[dict], today: date | None = None) -> list[dict]:
    today = today or datetime.now(SHANGHAI).date()
    seen = set()
    out = []
    for item in records:
        identity = _identity(item) if isinstance(item, dict) else None
        if not identity or identity[0] in seen:
            continue
        vid, url = identity
        seen.add(vid)
        day = _date(item.get("publish_time") or item.get("published_at"))
        views = _number(item.get("views"))
        age = max(1, (today - day).days) if day and day <= today else None
        parts = [_number(item.get(k)) for k in ("likes", "shares", "saves")]
        parts.append(_number(item.get("comments", item.get("review_count"))))
        available = [n for n in parts if n is not None]
        out.append(
            dict(
                video_id=vid,
                source_url=url,
                views=views,
                published_at=day.isoformat() if day else None,
                views_per_day=round(views / age, 3) if age and views is not None else None,
                engagement_rate=round(sum(available) / views, 6) if views and available else None,
                save_rate=round(parts[2] / views, 6) if views and parts[2] is not None else None,
                viral_score=None,
                viral_rank=None,
            )
        )
    valid = [r for r in out if r["views_per_day"] is not None and r["engagement_rate"] is not None]
    v, e, s = (_percentiles(valid, k) for k in ("views_per_day", "engagement_rate", "save_rate"))
    for r in valid:
        key = r["video_id"]
        score = (
            (0.5 * v[key] + 0.3 * e[key] + 0.2 * s[key])
            if key in s
            else (0.6 * v[key] + 0.4 * e[key])
        )
        r["viral_score"] = round(score, 6)
    for i, r in enumerate(sorted(valid, key=lambda x: -x["viral_score"]), 1):
        r["viral_rank"] = i
    return sorted(out, key=lambda x: x["viral_rank"] or math.inf)
