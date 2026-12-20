"""Manual evidence tied to an exact project video. No network retrieval or inference."""

from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    UrlConstraints,
    field_validator,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import hotspots
from app.auth import DB, Access, Account, log_event, membership, require_editor
from app.models import Asset, AssetVersion, Member, Project, ResearchItem, ResearchVersion

router = APIRouter(tags=["research"])
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


def source_key(url: str) -> str:
    """Hash a Pydantic-canonical URL. Keep identity parameters and their original escapes."""
    base, _, query = url.partition("#")[0].partition("?")
    params = [p for p in query.split("&") if p and not p.lower().startswith("utm_")]
    params.sort(key=lambda p: p.partition("=")[0])  # stable for repeated keys
    canonical = base + ("?" + "&".join(params) if params else "")
    return sha256(canonical.encode()).hexdigest()


class Source(StrictInput):
    source_type: Literal["viral_pool", "manual_url"] = "manual_url"
    # M1 stores HttpUrl in ASCII. One Unicode character may expand to 12 bytes of escapes.
    source_url: Annotated[AnyHttpUrl, UrlConstraints(max_length=2083 * 12)]
    asset_version_id: UUID | None = None

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if self.source_url.username or self.source_url.password:
            raise ValueError("参考链接不能包含登录凭据。")
        if self.asset_version_id is None:
            # A saved link must still fit M1's upload form when picked again.
            HttpUrl(str(self.source_url))
        return self


class ItemView(Source):
    source_channel: hotspots.Channel = "manual"
    category: str | None = None
    creator: str | None = None
    gmv: str | float | None = None
    orders: int | None = None
    views: int | None = None
    er: float | None = None
    published_at: str | None = None
    recommended_mode: Literal["mix", "clone"] = "clone"
    recommended_reason: str = "尚无可靠分段。无法核实素材覆盖度。建议先复刻拆解。"

    source_key: str
    metrics_json: dict | None = None
    evidence_id: str | None = None
    id: UUID
    project_id: UUID
    status: Literal["waiting_input", "ready_for_annotation"]


def view(row: ResearchItem) -> ItemView:
    return ItemView(
        **hotspots.fields(row),
        id=row.id,
        project_id=row.project_id,
        source_url=row.source_url,
        source_type=row.source_type,
        source_key=row.source_key,
        metrics_json=row.metrics_json,
        evidence_id=row.evidence_id,
        asset_version_id=row.asset_version_id,
        status="ready_for_annotation" if row.asset_version_id else "waiting_input",
    )


@router.get("/projects/{project_id}/research-items")
def items(
    db: DB,
    member: Access,
    limit: Limit = 50,
    offset: Offset = 0,
    waiting_only: bool = False,
    sort_by: hotspots.Sort = "gmv",
    category: str | None = None,
    creator: str | None = None,
    exact_creator: bool = False,
    creator_id: Annotated[str, Query(pattern=r"^[0-9]{1,32}$")] | None = None,
    source_channel: hotspots.Channel | None = None,
    asset_version_id: UUID | None = None,
) -> list[ItemView]:
    query = select(ResearchItem).where(ResearchItem.project_id == member.project_id)
    if asset_version_id is not None:
        query = query.where(ResearchItem.asset_version_id == asset_version_id)
    if waiting_only:
        query = query.where(ResearchItem.asset_version_id.is_(None))
    rows = db.scalars(query.order_by(ResearchItem.created_at.desc(), ResearchItem.id))
    results = [
        view(row)
        for row, _ in hotspots.page(
            rows,
            sort_by,
            category,
            creator,
            source_channel,
            offset,
            limit,
            exact_creator=exact_creator,
            creator_id=creator_id,
        )
    ]
    hotspots.recommendations(db, member.project_id, results)
    return results


@router.post("/projects/{project_id}/research-items")
def register(data: Source, db: DB, member: Access) -> ItemView:
    require_editor(member)
    return register_source(data, db, member)


def register_source(data: Source, db: Session, member: Member) -> ItemView:
    url = str(data.source_url)
    key = source_key(url)
    pid = member.project_id
    # Serialize registration per project without upgrading concurrent upload FK locks.
    project = select(Project.id).where(Project.id == pid)
    db.execute(project.with_for_update(key_share=True))  # PostgreSQL FOR NO KEY UPDATE
    query = select(ResearchItem).where(
        ResearchItem.project_id == pid, ResearchItem.source_key == key
    )
    if data.asset_version_id:
        allowed = db.scalar(
            select(Asset.reference_url)
            .join(AssetVersion, AssetVersion.asset_id == Asset.id)
            .where(
                AssetVersion.id == data.asset_version_id,
                Asset.project_id == pid,
                Asset.scope == "reference_only",
            )
        )
        if not allowed or source_key(allowed) != key:
            raise HTTPException(422, "请绑定当前项目中来源链接一致的参考 MP4。")
        exact = db.scalar(query.where(ResearchItem.asset_version_id == data.asset_version_id))
        if exact:
            return view(exact)
        row = db.scalar(
            query.where(ResearchItem.asset_version_id.is_(None)).order_by(
                ResearchItem.created_at, ResearchItem.id
            )
        )
        url = allowed  # Downstream source integrity checks use the exact bound asset URL.
    else:
        row = db.scalar(query.order_by(ResearchItem.created_at.desc(), ResearchItem.id))
        if row:
            return view(row)
    if row is None:
        row = ResearchItem(
            project_id=pid,
            source_url=url,
            source_key=key,
            source_type=data.source_type,
            actor_id=member.user_id,
        )
        db.add(row)
    # Bind an empty item once. A replacement video gets a separate history.
    row.source_url = url
    row.asset_version_id = data.asset_version_id
    db.flush()
    log_event(
        db,
        member,
        "research.bound" if data.asset_version_id else "research.link",
        row.id,
        asset_version_id=str(data.asset_version_id) if data.asset_version_id else None,
    )
    return view(row)


class Segment(StrictInput):
    start_ms: int = Field(strict=True, ge=0)
    end_ms: int = Field(strict=True, gt=0)
    observation: Note
    hypothesis: Note | None = None
    uncertain: bool = Field(default=False, strict=True)


class Draft(StrictInput):
    request_key: UUID
    previous_version: int = Field(ge=0, strict=True)
    segments: list[Segment] = Field(min_length=1, max_length=100)


class Evidence(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    item_id: UUID
    actor_id: UUID
    asset_version_id: UUID
    version: int
    segments: list[Segment]
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        # SQLite drops the timezone of our UTC defaults. PostgreSQL uses the session zone.
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def accessible_item(db: DB, account: Account, item_id: UUID):
    row = db.get(ResearchItem, item_id)
    if row is None:
        raise HTTPException(404, "项目不存在或不可访问。")
    return row, membership(row.project_id, db, account)


@router.get("/research-items/{item_id}/versions")
def versions(
    item_id: UUID,
    db: DB,
    account: Account,
    limit: Limit = 50,
    offset: Offset = 0,
    before_version: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
) -> list[Evidence]:
    accessible_item(db, account, item_id)
    query = select(ResearchVersion).where(ResearchVersion.item_id == item_id)
    if before_version is not None:
        query = query.where(ResearchVersion.version < before_version)
    rows = db.scalars(query.order_by(ResearchVersion.version.desc()).limit(limit).offset(offset))
    return [Evidence.model_validate(row) for row in rows]


@router.post("/research-items/{item_id}/versions")
def save(item_id: UUID, data: Draft, db: DB, account: Account) -> Evidence:
    item, member = accessible_item(db, account, item_id)
    require_editor(member)
    if not item.asset_version_id:
        raise HTTPException(409, "waiting_input · 需要先绑定参考视频。")
    db.execute(select(ResearchItem.id).where(ResearchItem.id == item_id).with_for_update())
    history = select(ResearchVersion).where(ResearchVersion.item_id == item_id)
    prior = db.scalar(history.where(ResearchVersion.request_key == data.request_key))
    segments = [s.model_dump() for s in data.segments]
    if prior:
        if (
            prior.actor_id != member.user_id
            or prior.version != data.previous_version + 1
            or prior.segments != segments
        ):
            raise HTTPException(409, "请求标识已用于不同的拆解。")
        return Evidence.model_validate(prior)
    latest = db.scalar(history.order_by(ResearchVersion.version.desc()).limit(1))
    if data.previous_version != (latest.version if latest else 0):
        raise HTTPException(409, "拆解已更新。请重新打开后核对。")
    media = db.get_one(AssetVersion, item.asset_version_id)
    last_end = 0
    for s in data.segments:
        if not last_end <= s.start_ms < s.end_ms <= media.duration_ms:
            raise HTTPException(422, "时间段须按顺序排列、互不重叠且在视频时长内。")
        last_end = s.end_ms
    result = ResearchVersion(
        item_id=item.id,
        actor_id=member.user_id,
        asset_version_id=media.id,
        version=data.previous_version + 1,
        request_key=data.request_key,
        segments=segments,
    )
    db.add(result)
    db.flush()
    log_event(
        db,
        member,
        "research.annotated",
        result.id,
        item_id=str(item.id),
        version=result.version,
        asset_version_id=str(media.id),
    )
    return Evidence.model_validate(result)
