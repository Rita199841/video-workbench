"""Human decisions stay with a specific output. Only an explicit revision creates new work."""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets
from app.auth import DB, Account, log_event, membership, require_editor
from app.harness import render_audio, renders
from app.harness.analysis_schema import Approval, Input, Timestamp
from app.harness.story_schema import Short
from app.integrations.caption_style import CaptionStyle
from app.media_response import PRIVATE
from app.models import Member, RenderReview, RenderRun

router = APIRouter(tags=["render-reviews"])
Note = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$"),
]
Action = Literal["comment", "approved", "changes_requested"]
Severity = Literal["note", "change", "blocker"]


class ReviewInput(Input):
    request_key: UUID
    output_version_id: UUID
    action: Action
    message: Note
    at_ms: int | None = Field(default=None, ge=0, strict=True)
    severity: Severity | None = None
    exception_reason: Note | None = None

    @model_validator(mode="after")
    def fields_for_action(self):
        if self.action == "comment":
            if self.at_ms is None or not self.severity or self.exception_reason:
                raise ValueError("请指定批注时间点和级别。")
        elif (
            self.at_ms is not None
            or self.severity
            or (self.exception_reason and self.action != "approved")
        ):
            raise ValueError("审核决定与时间点批注须分别提交。")
        return self


class ReviewSubmission(ReviewInput):
    exception_comment_ids: set[UUID] | None = None


class RenderRevision(Input):
    request_key: UUID
    output_version_id: UUID
    comment_id: UUID
    subtitle: Short
    asset_version_id: UUID
    confirmed: Approval
    soundtrack: render_audio.Soundtrack | None = None


class ReviewEvent(ReviewInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    actor_id: UUID
    shot_number: int | None
    carried_from_id: UUID | None
    created_at: Timestamp


class ReviewShot(BaseModel):
    duration_ms: int
    caption_style: CaptionStyle | None = None
    picture_id: UUID | None = None
    picture_sha256: str | None = None
    number: int
    start_ms: int
    end_ms: int
    subtitle: str
    voiceover: str
    asset_version_id: UUID


class ReviewSheet(BaseModel):
    render: renders.RenderView
    events: list[ReviewEvent]
    shots: list[ReviewShot]
    child_render_id: UUID | None


def _load(db: Session, account: Account, rid: UUID, write=False) -> tuple[RenderRun, Member]:
    row = db.get(RenderRun, rid, with_for_update=write)
    if not row:
        raise HTTPException(404, "审核片不可访问。")
    member = membership(row.project_id, db, account)
    if write:
        db.refresh(member, with_for_update={"read": True})
    if row.status != "waiting_review" or not row.output_version_id or not row.artifacts:
        raise HTTPException(409, "审核片尚未就绪。")
    return row, member


def _shots(row: RenderRun) -> list[ReviewShot]:
    # Use the same cumulative frame boundaries as the SVML compiler.
    elapsed = start = 0
    result = []
    for i, shot in enumerate(row.inputs["shots"], 1):
        elapsed += shot["duration_ms"]
        frame = (elapsed * 30 + 500) // 1000
        end = (frame * 1000 + 29) // 30
        result.append(
            ReviewShot(
                number=i,
                duration_ms=shot["duration_ms"],
                caption_style=row.inputs.get("styles", {}).get(str(i - 1)),
                picture_id=row.inputs.get("pictures", {}).get(str(i - 1), {}).get("id"),
                picture_sha256=row.inputs.get("pictures", {}).get(str(i - 1), {}).get("sha256"),
                start_ms=start,
                end_ms=end,
                asset_version_id=shot["asset_version_id"],
                subtitle=shot["subtitle"],
                voiceover=shot.get("voiceover", ""),
            )
        )
        start = end
    return result


def _sheet(db: Session, row: RenderRun) -> ReviewSheet:
    events = db.scalars(
        select(RenderReview)
        .where(RenderReview.render_id == row.id)
        .order_by(RenderReview.created_at, RenderReview.id)
    )
    return ReviewSheet(
        render=renders.view(db, row),
        shots=_shots(row),
        events=[ReviewEvent.model_validate(event) for event in events],
        child_render_id=renders.child(db, row.id),
    )


@router.get("/renders/{rid}/review")
def read_review(rid: UUID, db: DB, account: Account, response: Response) -> ReviewSheet:
    row, _ = _load(db, account, rid)
    response.headers.update(PRIVATE)
    return _sheet(db, row)


@router.post("/reviews")
@router.post("/renders/{rid}/review")
def review(
    rid: UUID,
    data: ReviewSubmission,
    db: DB,
    account: Account,
    store: assets.Store,
    response: Response,
) -> ReviewSheet:
    response.headers.update(PRIVATE)
    row, member = _load(db, account, rid, True)
    if row.output_version_id != data.output_version_id:
        raise HTTPException(409, "成片版本不匹配。")
    if data.action != "comment":
        require_editor(member)
    if data.exception_reason and member.role != "admin":
        raise HTTPException(403, "例外通过需要项目管理员权限。")
    sheet = _sheet(db, row)
    unresolved = {e.id for e in sheet.events if e.severity in ("blocker", "change")}
    if data.exception_reason:
        if data.exception_comment_ids != unresolved:
            raise HTTPException(409, "需处理批注已变化。请关闭确认框后刷新记录并逐项复核。")
    elif data.exception_comment_ids is not None:
        raise HTTPException(422, "仅例外通过可以指定批注。")
    fields = data.model_dump(exclude={"exception_comment_ids"})
    for event in sheet.events:
        if event.request_key == data.request_key:
            if event.actor_id != member.user_id or any(
                getattr(event, k) != v for k, v in fields.items()
            ):
                raise HTTPException(409, "此请求编号已用于其他意见。")
            return sheet
    if row.review_decision:
        raise HTTPException(409, "此版已审核。请查看最新版本。")
    shot = None
    if data.action == "comment":
        if data.at_ms >= row.duration_ms:
            raise HTTPException(422, "时间点必须位于成片内。")
        shot = next(s.number for s in sheet.shots if s.start_ms <= data.at_ms < s.end_ms)
    else:
        if data.action == "changes_requested" and not sheet.events:
            raise HTTPException(409, "请先添加目标镜头的时间点批注。")
        if data.action == "approved":
            if unresolved and not data.exception_reason:
                raise HTTPException(409, "有未解决的阻断或需修改项。请退回或由管理员说明例外。")
            if not unresolved and data.exception_reason:
                raise HTTPException(422, "没有需要例外处理的问题。")
            root = db.get_one(RenderRun, row.root_delivery_task_id, with_for_update=True)
            if root.selected_output_version_id:
                raise HTTPException(409, "交付已选定审核版本。")
            renders._read(
                store,
                renders._key(row.project_id, row.output_version_id, "video"),
                row.artifacts["video"],
                "video",
            )
            root.selected_output_version_id = row.output_version_id
        row.review_decision = data.action

    event = RenderReview(
        id=uuid4(), render_id=rid, actor_id=member.user_id, shot_number=shot, **fields
    )
    db.add(event)
    log_event(
        db,
        member,
        "render." + data.action,
        rid,
        request_key=str(data.request_key),
        review_id=str(event.id),
        output_version_id=str(row.output_version_id),
        root_delivery_task_id=str(row.root_delivery_task_id),
        shot_number=shot,
        exception=bool(data.exception_reason),
        exception_comment_ids=sorted(map(str, data.exception_comment_ids or ())),
    )
    db.flush()
    return _sheet(db, row)


@router.post("/renders/{rid}/revisions", status_code=202)
def revise(
    rid: UUID,
    data: RenderRevision,
    db: DB,
    account: Account,
    background: BackgroundTasks,
    store: assets.Store,
) -> renders.RenderView:
    row, member = _load(db, account, rid, True)
    require_editor(member)
    if not data.confirmed:
        raise HTTPException(422, "请明确确认返修内容。")
    if (
        data.output_version_id != row.output_version_id
        or row.review_decision != "changes_requested"
    ):
        raise HTTPException(409, "请从已退回的版本发起返修。")
    parent = renders._parent(db, row.storyboard_id, lock=True)
    request = renders.RenderStart(
        request_key=data.request_key,
        script_version_id=row.script_version_id,
        confirmed=True,
        soundtrack=data.soundtrack,
    )
    patch = data.model_dump(mode="json", exclude={"request_key", "confirmed", "soundtrack"})
    return renders.submit(db, member, parent, request, background, store, row, patch)
