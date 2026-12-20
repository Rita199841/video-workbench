"""Objective observations only. Do not infer sales from reach or composite scores."""

from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Literal

from sqlalchemy import select

from app.integrations.track_a.assignment import Clip, allocate
from app.models import Asset, AssetVersion, Project, TrackARun

Channel = Literal["tts_api", "sorftime", "manual"]
Sort = Literal["gmv", "orders", "views", "er", "published_at"]


def fields(row):
    m = row.metrics_json or {}
    official = m if m.get("source") in ("tts_official", "tts_api") else m.get("tts", {})
    public = m.get("sorftime") or m

    def first(*keys):
        return next(
            (d[k] for d in (official, public) for k in keys if d.get(k) not in (None, "")), None
        )

    return dict(
        source_channel="tts_api"
        if official
        else "sorftime"
        if public.get("source") == "sorftime" or m.get("sorftime")
        else "manual",
        category=first("category", "category_name", "category_code"),
        creator=first("author_name", "creator", "author_id"),
        gmv=official.get("gmv"),
        orders=official.get("sku_orders", official.get("orders")),
        views=first("views"),
        er=first("engagement_rate", "er"),
        published_at=first("publish_time", "published_at"),
    )


def page(
    rows,
    sort_by,
    category,
    creator,
    channel,
    offset,
    limit,
    *,
    exact_creator=False,
    creator_id=None,
):
    def number(value):
        try:
            n = Decimal(str(value))
            if n.is_finite():
                return (True, n)
        except InvalidOperation:
            pass
        return (False, 0)

    def order(pair):
        f = pair[1]
        if sort_by == "published_at":
            return str(f[sort_by] or "")
        return (number(f[sort_by]), number(f["orders"]) if sort_by == "gmv" else ())

    selected = []
    for row in rows:
        f = fields(row)
        metrics = row.metrics_json or {}
        public = metrics.get("sorftime") or metrics
        official = metrics.get("tts") or metrics
        if channel and f["source_channel"] != channel:
            if channel != "sorftime" or public.get("source") != "sorftime":
                continue
        # A monitored search term is provenance, not an inferred product category.
        terms = {term.casefold() for term in public.get("search_terms", [])}
        by_creator = public.get("mode") == "creator"
        if category and category.casefold() != str(f["category"] or "").strip().casefold():
            if by_creator or category.casefold() not in terms:
                continue
        if creator_id:
            if creator_id != str(official.get("author_id") or ""):
                continue
        elif creator:
            needle = creator.strip().removeprefix("@").casefold()
            labels = {str(f["creator"] or "").strip().removeprefix("@").strip().casefold()}
            if by_creator:
                labels.update(term.removeprefix("@") for term in terms)
            if exact_creator and needle not in labels:
                continue
            if not exact_creator and not any(needle in label for label in labels):
                continue
        selected.append((row, f))
    return sorted(selected, key=order, reverse=True)[offset : offset + limit]


def recommendations(db, pid, items):
    if not items:
        return
    pack = db.get_one(Project, pid).pack_config or {}
    common = {
        k for k, v in pack.get("category_catalog", {}).items() if v.get("scope") == "common"
    } | {"COMMON"}
    clips = [
        Clip(vid, aid, p, c, ms)
        for vid, aid, p, c, ms in db.execute(
            select(
                AssetVersion.id,
                Asset.id,
                Asset.product_code,
                Asset.category_code,
                AssetVersion.duration_ms,
            )
            .join_from(Asset, AssetVersion)
            .where(
                Asset.project_id == pid, Asset.scope.in_(("licensed_editable", "internal_original"))
            )
        )
    ]
    latest = {}
    for run in db.scalars(
        select(TrackARun)
        .where(TrackARun.item_id.in_([i.id for i in items]))
        .order_by(TrackARun.version.desc())
    ):
        latest.setdefault(run.item_id, run)
    for item in items:
        if run := latest.get(item.id):
            product = (run.mix_policy or {}).get("product_code", "common")
            inventory = {x["asset_version_id"]: x["category_code"] for x in run.inventory}
            stock = [
                Clip(
                    c.version, c.asset, c.product, c.category or inventory.get(str(c.version)), c.ms
                )
                for c in clips
            ]
            lines = [SimpleNamespace(**s) for s in run.segments]
            choices = allocate(lines, stock, product, pack.get("category_fallback_map", {}), common)
            needed = len(lines)
            count = sum(map(bool, choices))
            message = f"按分类、时长和不重复规则。可剪辑素材覆盖 {count}/{needed} 段"
        else:
            m = item.metrics_json or {}
            needed = m.get("segment_count") or m.get("shot_count")
            count = len({c.asset for c in clips})
            if not isinstance(needed, int) or not 1 <= needed <= 60:
                continue
            message = f"参考片 {needed} 段。项目有 {count} 条不同可剪辑素材。分类时长待预检"
        covered = bool(needed and count >= needed)
        item.recommended_mode = "mix" if covered else "clone"
        item.recommended_reason = message + ("。建议混剪。" if covered else "。建议复刻。")
