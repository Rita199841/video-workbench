"""The same deterministic selection drives boards, promotion and rights export."""

import csv
import io
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.integrations.titles import _safe_cell
from app.integrations.tts_analytics.snapshot import COUNTS, MONEY, RATES, SCOPE

METRICS = {
    "attributed_gmv": "成交",
    "ctor": "转化",
    "video_finish_rate": "完播",
    "engagement_rate": "互动",
}
Id = Annotated[str, Field(pattern=r"^[0-9]{1,32}$")]


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: Id | None = None
    creator_id: Id | None = None
    published_from: date | None = None
    published_to: date | None = None
    min_views: int = Field(default=3000, ge=0)
    min_clicks: int = Field(default=100, ge=0)
    top: int = Field(default=5, ge=1, le=50)

    @model_validator(mode="after")
    def range_check(self) -> Self:
        if self.published_from and self.published_to and self.published_from > self.published_to:
            raise ValueError("发布日期范围无效")
        return self

    def matches(self, row):
        if self.product_id and self.product_id not in row.product_ids_json:
            return False
        if self.creator_id and self.creator_id != row.author_id:
            return False
        if self.published_from or self.published_to:
            if not row.publish_time:
                return False
            posted = date.fromisoformat(row.publish_time[:10])
            if (self.published_from and self.published_from > posted) or (
                self.published_to and self.published_to < posted
            ):
                return False
        return True


def observation(row):
    return dict(
        video_id=row.video_id,
        video_title=row.video_title,
        publish_time=row.publish_time,
        product_ids=row.product_ids_json,
        author_id=row.author_id,
        author_name=row.author_name,
        category=getattr(row, "category", None),
        detail_status=row.detail_status,
        evidence_id=row.evidence_id,
        rights_status=row.rights_status,
        media_reuse_status=row.media_reuse_status,
        **{key: getattr(row, key) for key in COUNTS},
        **{key: getattr(row, key + "_str") for key in (*MONEY, *RATES)},
    )


def commerce(row):
    return all(
        row[key] is not None and Decimal(row[key]) > 0
        for key in ("attributed_gmv", "ctor", "video_finish_rate", "product_clicks", "views")
    )


def calculate(observations, filters):
    rows = [observation(r) for r in observations if filters.matches(r)]
    qualified = [r for r in rows if r["views"] and r["views"] >= filters.min_views]
    boards, reasons, creators = {}, defaultdict(list), defaultdict(set)
    for r in qualified:
        if r["author_id"] and commerce(r) and r["product_clicks"] >= filters.min_clicks:
            for product in r["product_ids"]:
                creators[product].add(r["author_id"])
    for key, name in METRICS.items():
        eligible = [
            r
            for r in qualified
            if r[key] is not None
            and (key != "ctor" or (r["product_clicks"] or 0) >= max(1, filters.min_clicks))
        ]
        eligible.sort(key=lambda r: (Decimal(r[key]).copy_negate(), -r["views"], r["video_id"]))
        boards[key] = []
        for rank, row in enumerate(eligible[: filters.top], 1):
            boards[key].append(dict(row, rank=rank, value=row[key]))
            reasons[row["video_id"]].append(f"{name}第{rank}名")
    candidates = []
    for r in qualified:
        if names := reasons.get(r["video_id"]):
            product = filters.product_id
            candidates.append(
                dict(
                    r,
                    reason="、".join(names),
                    hits=len(names),
                    target_product_id=product,
                    independent_creators=len(creators[product]) if product else None,
                    commerce_verified=commerce(r) and r["product_clicks"] >= filters.min_clicks,
                )
            )
    candidates.sort(key=lambda r: (-r["hits"], -r["views"], r["video_id"]))
    summary = dict(
        scope=SCOPE,
        matched_count=len(rows),
        candidate_count=len(candidates),
        detail_status=dict(Counter(r["detail_status"] for r in rows)),
    )
    return dict(summary=summary, boards=boards, candidates=candidates)


def export_csv(rows):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(
        "media_url video_url video_id creator video_title authorization evidence_id".split()
    )
    for row in rows:
        writer.writerow(
            [
                "",
                "",
                row["video_id"],
                _safe_cell(row["author_name"] or ""),
                _safe_cell(row["video_title"] or ""),
                "UNKNOWN",
                row["evidence_id"],
            ]
        )
    return buf.getvalue().encode("utf-8-sig")
