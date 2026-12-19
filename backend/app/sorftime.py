"""Project-scoped Sorftime plans and durable, at-most-once spend receipts."""

from hashlib import sha256
from typing import Literal, Self

from fastapi import APIRouter, HTTPException
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import select

from app.auth import DB, Access, log_event, require_editor
from app.daily_config import (
    PoolPolicy,
    Query,
    Quota,
    Rate,
    SearchMode,
    Site,
    StrictModel,
    Views,
    Weights,
    Window,
    checked_queries,
    rules,
)
from app.harness import daily_automation as engine
from app.harness.paid import lock_editor
from app.integrations.viral_pool import MCPSorftimeClient
from app.integrations.viral_pool.collection import collect, estimate
from app.models import AuditEvent
from app.research import ItemView, view

router = APIRouter(prefix="/projects/{project_id}/research/sorftime", tags=["research"])


class SorftimePlan(StrictModel):
    mode: SearchMode | Literal["video_ids"]
    queries: list[Query] = Field(min_length=1, max_length=10)
    site: Site = "US"
    pages: int = Field(default=1, ge=1, le=5)

    @model_validator(mode="after")
    def validate_plan(self) -> Self:
        self.queries = checked_queries(self.mode, self.queries)
        if self.mode == "video_ids" and self.pages != 1:
            raise ValueError("按视频 ID 查询不支持分页。")
        return self


class SorftimeEstimate(SorftimePlan):
    configured: bool
    planned_calls: int
    planned_points: int


class SorftimeFetch(SorftimePlan):
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")
    confirm_points: StrictBool
    published_within_days: Window | None = None
    min_views: Views | None = None
    min_engagement_rate: Rate | None = None
    ranked_candidates: Quota | None = None
    high_view_supplement: Quota | None = None
    weights: Weights | None = None


class SorftimeResult(StrictModel):
    planned_points: int
    returned_count: int
    total: int
    ranked: int
    high_views: int
    excluded: int
    added: int
    items: list[ItemView]


@router.post("/preflight")
def preflight(data: SorftimePlan, member: Access) -> SorftimeEstimate:
    calls, points = estimate(data.mode, data.queries, data.pages)
    try:
        MCPSorftimeClient()
        configured = True
    except ValueError:
        configured = False
    return SorftimeEstimate(
        **data.model_dump(), configured=configured, planned_calls=calls, planned_points=points
    )


@router.post("/fetch")
def fetch(data: SorftimeFetch, db: DB, member: Access) -> SorftimeResult:
    require_editor(member)
    if not data.confirm_points:
        raise HTTPException(422, "请先确认预计消耗积分。")
    pid, uid = member.project_id, member.user_id
    digest = sha256(data.model_dump_json().encode()).hexdigest()
    project = engine._lock(db, pid)
    lock_editor(db, pid, uid)

    def receipt(action):
        return db.scalar(
            select(AuditEvent).filter_by(target_id=pid, action=action, request_key=data.request_id)
        )

    previous = receipt("sorftime.requested")
    if previous:
        if previous.actor_id != uid or previous.details["digest"] != digest:
            raise HTTPException(409, "该请求编号已用于其他采集参数或操作者。")
        if done := receipt("sorftime.fetched"):
            return SorftimeResult.model_validate_json(done.details["result"])
        raise HTTPException(409, "采集进行中或未收到完整回执。请核对积分。不要重复发起。")
    try:
        client = MCPSorftimeClient()
    except ValueError:
        raise HTTPException(409, "请先在服务端配置 Sorftime 地址或私有密钥文件。") from None
    policy = PoolPolicy.model_validate(
        {
            **rules(project.pack_config).model_dump(include=set(PoolPolicy.model_fields)),
            **data.model_dump(include=set(PoolPolicy.model_fields), exclude_none=True),
        }
    )
    calls, points = estimate(data.mode, data.queries, data.pages)
    log_event(
        db,
        member,
        "sorftime.requested",
        pid,
        request_key=data.request_id,
        digest=digest,
        planned_points=points,
        planned_calls=calls,
        mode=data.mode,
        site=data.site,
        policy=policy.model_dump(),
    )
    # The unique receipt survives timeout, process exit and partial responses.
    # Release the project and membership locks before all network I/O.
    db.commit()
    try:
        count, rows = collect(
            client, data.mode, data.queries, data.site, data.pages, engine.today(), policy
        )
    except Exception:
        log_event(
            db,
            member,
            "sorftime.unconfirmed",
            pid,
            request_key=data.request_id,
            planned_points=points,
        )
        db.commit()
        raise HTTPException(502, "采集未完成。积分状态待核实。请勿重复发起。") from None
    engine._lock(db, pid)
    lock_editor(db, pid, uid)
    added, acquired = engine.acquire(db, member, rows, "manual_fetch")
    result = SorftimeResult(
        planned_points=points,
        returned_count=count,
        total=len(acquired),
        added=len(added),
        items=[view(item) for item, _ in acquired],
        **{
            pool: sum(row["pool"] == pool for _, row in acquired)
            for pool in ("ranked", "high_views", "excluded")
        },
    )
    log_event(
        db,
        member,
        "sorftime.fetched",
        pid,
        request_key=data.request_id,
        planned_points=points,
        returned_count=count,
        added=result.added,
        result=result.model_dump_json(),
    )
    return result
