"""Project-scoped TTS offline analytics. No remote API or media authorization."""

from datetime import date, datetime
from hashlib import sha256
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.auth import DB, Access, log_event, require_editor
from app.cost_report import CostReportView, cost_report
from app.harness.daily_automation import _lock
from app.harness.paid import lock_editor
from app.integrations.tts_analytics.boards import Filters, Id, calculate, export_csv, observation
from app.integrations.tts_analytics.snapshot import MAX_BYTES, parse_snapshot
from app.models import AuditEvent, ResearchItem, TtsSnapshot, TtsVideoObservation
from app.research import Source, register_source

router = APIRouter(prefix="/projects/{project_id}/analytics/tts", tags=["analytics"])
Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.:-]{1,128}$")]
Selection = Annotated[list[Id], Field(min_length=1, max_length=20)]


class ImportSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: Key
    shop_label: str = Field(min_length=1, max_length=120)
    market: str | None = Field(default=None, max_length=16)
    snapshot_json: str = Field(description="离线 JSON 原文。UTF-8 不超过 10 MiB。")


class SnapshotView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    shop_label: str
    market: str
    currency: str
    timezone: str
    date_start: date
    date_end: date
    raw_sha256: str
    total_count: int | None
    loaded_count: int
    has_more: bool
    detail_status_json: dict[str, int]
    summary_json: dict
    created_at: datetime


class VideoMetrics(BaseModel):
    category: str | None = None
    video_id: Id
    video_title: str | None
    publish_time: str | None
    author_id: str | None
    author_name: str | None
    product_ids: list[Id]
    detail_status: str
    evidence_id: str
    rights_status: str
    media_reuse_status: str
    views: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    product_impressions: int | None
    product_clicks: int | None
    sku_orders: int | None
    items_sold: int | None
    gmv: str | None
    indirect_gmv: str | None
    attributed_gmv: str | None
    gpm: str | None
    ctr: str | None
    ctor: str | None
    video_finish_rate: str | None
    engagement_rate: str | None


class Ranking(VideoMetrics):
    rank: int
    value: str


class Boards(BaseModel):
    attributed_gmv: list[Ranking]
    ctor: list[Ranking]
    video_finish_rate: list[Ranking]
    engagement_rate: list[Ranking]


class Candidate(VideoMetrics):
    hits: int
    reason: str
    target_product_id: Id | None
    independent_creators: int | None
    commerce_verified: bool


class Coverage(BaseModel):
    scope: str
    matched_count: int
    candidate_count: int
    detail_status: dict[str, int]


class BoardView(BaseModel):
    snapshot: SnapshotView
    summary: Coverage
    boards: Boards
    candidates: list[Candidate]
    cost: CostReportView


class Promote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: Key
    video_ids: Selection
    filters: Filters = Field(default_factory=Filters)


class ExportSelection(Filters):
    video_ids: Selection


def receipt(db, member, action, data):
    pid = member.project_id
    _lock(db, pid)
    lock_editor(db, pid, member.user_id)
    old = db.scalar(
        select(AuditEvent).filter_by(target_id=pid, action=action, request_key=data.request_id)
    )
    digest = sha256(data.model_dump_json().encode()).hexdigest()
    if old and (old.actor_id != member.user_id or old.details["digest"] != digest):
        raise HTTPException(409, "请求编号已用于其他参数或操作人。")
    return digest, old


def snapshot(db, pid, sid):
    batch = db.scalar(select(TtsSnapshot).filter_by(project_id=pid, id=sid))
    if not batch:
        raise HTTPException(404, "未找到项目快照。")
    return batch


@router.post("/import")
def import_snapshot(data: ImportSnapshot, db: DB, member: Access) -> SnapshotView:
    require_editor(member)
    pid = member.project_id
    if not data.shop_label.strip() or "\x00" in data.shop_label:
        raise HTTPException(422, "请填写店铺标签。")
    if len(data.snapshot_json.encode()) > MAX_BYTES:
        raise HTTPException(413, "离线快照上限 10 MiB。")
    try:
        meta, rows = parse_snapshot(data.snapshot_json, data.market)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    action = "tts.imported"
    digest, old = receipt(db, member, action, data)
    if old:
        return SnapshotView.model_validate(snapshot(db, pid, UUID(old.details["snapshot_id"])))
    batch = db.scalar(select(TtsSnapshot).filter_by(project_id=pid, raw_sha256=meta["raw_sha256"]))
    if not batch:
        batch = TtsSnapshot(
            project_id=pid, actor_id=member.user_id, shop_label=data.shop_label.strip(), **meta
        )
        db.add(batch)
        db.flush()
        db.add_all(TtsVideoObservation(project_id=pid, snapshot_id=batch.id, **r) for r in rows)
    log_event(
        db,
        member,
        action,
        pid,
        request_key=data.request_id,
        digest=digest,
        snapshot_id=str(batch.id),
        loaded_count=batch.loaded_count,
    )
    return SnapshotView.model_validate(batch)


@router.get("/snapshots")
def snapshots(db: DB, member: Access) -> list[SnapshotView]:
    return list(
        db.scalars(
            select(TtsSnapshot)
            .filter_by(project_id=member.project_id)
            .order_by(TtsSnapshot.created_at.desc())
        )
    )


def evaluate(db, batch, filters):
    return calculate(
        db.scalars(
            select(TtsVideoObservation).filter_by(project_id=batch.project_id, snapshot_id=batch.id)
        ),
        filters,
    )


@router.get("/snapshots/{snapshot_id}/videos")
def snapshot_videos(
    snapshot_id: UUID,
    db: DB,
    member: Access,
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[VideoMetrics]:
    """Read the full imported sample, including videos below leaderboard thresholds."""
    batch = snapshot(db, member.project_id, snapshot_id)
    rows = db.scalars(
        select(TtsVideoObservation)
        .filter_by(project_id=member.project_id, snapshot_id=batch.id)
        .order_by(TtsVideoObservation.video_id)
        .offset(offset)
        .limit(limit)
    )
    return [VideoMetrics(**observation(row)) for row in rows]


@router.get("/snapshots/{snapshot_id}/boards")
def boards(
    snapshot_id: UUID, filters: Annotated[Filters, Query()], db: DB, member: Access
) -> BoardView:
    batch = snapshot(db, member.project_id, snapshot_id)
    return BoardView(snapshot=batch, cost=cost_report(db, member), **evaluate(db, batch, filters))


def selected(db, batch, filters, ids):
    options = {r["video_id"]: r for r in evaluate(db, batch, filters)["candidates"]}
    if len(set(ids)) != len(ids) or not set(ids) <= options.keys():
        raise HTTPException(422, "请选择当前四榜中不重复的候选。")
    return [options[i] for i in ids]


@router.post("/snapshots/{snapshot_id}/promote")
def promote(snapshot_id: UUID, data: Promote, db: DB, member: Access) -> list[UUID]:
    require_editor(member)
    pid = member.project_id
    batch = snapshot(db, pid, snapshot_id)
    action = "tts.promoted"
    digest, old = receipt(db, member, action, data)
    if old:
        if old.details["snapshot_id"] != str(snapshot_id):
            raise HTTPException(409, "该请求编号已绑定其他快照。")
        return old.details["item_ids"]
    ids = []
    # A prior public observation may use the creator URL for the same video ID.
    known = {
        item.metrics_json["video_id"]: item
        for item in db.scalars(
            select(ResearchItem)
            .where(
                ResearchItem.project_id == pid,
                ResearchItem.metrics_json["video_id"].as_string().in_(data.video_ids),
            )
            .order_by(ResearchItem.created_at, ResearchItem.id)
        )
    }
    for row in selected(db, batch, data.filters, data.video_ids):
        url = f"https://www.tiktok.com/share/video/{row['video_id']}"
        item = known.get(row["video_id"])
        if item is None:
            view = register_source(Source(source_type="viral_pool", source_url=url), db, member)
            item = db.get_one(ResearchItem, view.id)
        previous = item.metrics_json or {}
        public = previous.get("sorftime")
        if previous.get("source") == "sorftime" and previous["video_id"] == row["video_id"]:
            public = {k: v for k, v in previous.items() if k != "tts"}
            public["evidence_id"] = item.evidence_id
        item.metrics_json = dict(
            row,
            source="tts_official",
            snapshot_id=str(batch.id),
            market=batch.market,
            currency=batch.currency,
            start=batch.date_start.isoformat(),
            end=batch.date_end.isoformat(),
        )
        if public:
            item.metrics_json["sorftime"] = public
        item.evidence_id = row["evidence_id"]
        ids.append(str(item.id))
    log_event(
        db,
        member,
        action,
        pid,
        request_key=data.request_id,
        digest=digest,
        snapshot_id=str(batch.id),
        item_ids=ids,
    )
    return ids


@router.get(
    "/snapshots/{snapshot_id}/export-ids",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def export_ids(
    snapshot_id: UUID, query: Annotated[ExportSelection, Query()], db: DB, member: Access
):
    require_editor(member)
    batch = snapshot(db, member.project_id, snapshot_id)
    payload = export_csv(selected(db, batch, query, query.video_ids))
    return Response(
        payload,
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="rights-review.csv"',
            "Cache-Control": "no-store",
        },
    )
