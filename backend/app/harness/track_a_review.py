"""Human, version-bound decisions and single-delivery selection for local mixes."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets
from app.auth import DB, Account, log_event, require_editor
from app.harness import track_a, track_a_mix
from app.harness.analysis_schema import Input, Timestamp
from app.harness.render_reviews import Action, Note, ReviewSubmission, Severity
from app.integrations.storage import StorageAdapter
from app.integrations.track_a.mix import FPS
from app.integrations.track_a.quality import assess
from app.media_response import PRIVATE
from app.models import AuditEvent, Member, RenderReview, ResearchItem, TrackAMix, TrackARun
from app.research import accessible_item

router = APIRouter(prefix="/track-a/mixes/{mix_id}", tags=["track-a"])


class MixChecks(Input):
    opening: StrictBool
    product: StrictBool
    semantics: StrictBool
    text: StrictBool
    continuity: StrictBool
    audio: StrictBool
    overall: StrictBool

    @model_validator(mode="after")
    def complete(self):
        if not all(self.model_dump().values()):
            raise ValueError("请逐项完成七项人工核对。")
        return self


class MixReviewRequest(ReviewSubmission):
    end_ms: int | None = Field(default=None, strict=True, gt=0)
    checks: MixChecks | None = None
    reviewed_comment_ids: set[UUID] = Field(default_factory=set)

    @model_validator(mode="after")
    def action_fields(self):
        if (self.action == "comment") != (self.end_ms is not None):
            raise ValueError("请在批注中指定时间范围。")
        if self.action == "approved":
            if self.checks is None:
                raise ValueError("请逐项确认审核结论。")
        elif self.checks or self.reviewed_comment_ids or self.exception_comment_ids is not None:
            raise ValueError("仅通过审核时可提交核对记录。")
        if self.exception_comment_ids is not None and not self.exception_reason:
            raise ValueError("例外通过须说明依据。")
        return self


class SelectMix(Input):
    request_key: UUID
    output_version_id: UUID
    previous_selected_output_version_id: UUID | None
    confirmed: StrictBool


class ReviseMix(track_a_mix.MixRequest):
    output_version_id: UUID


class MixReviewEvent(BaseModel):
    id: UUID
    source_version: int
    request_key: UUID
    actor_id: UUID
    output_version_id: UUID
    action: Action
    message: Note
    at_ms: int | None
    end_ms: int | None
    shot_number: int | None
    severity: Severity | None
    checks: MixChecks | None
    exception_reason: str | None
    reviewed_comment_ids: list[UUID]
    exception_comment_ids: list[UUID]
    created_at: Timestamp


class MixReviewSheet(track_a_mix.MixSelection):
    mix: track_a_mix.MixView
    events: list[MixReviewEvent]
    parent_events: list[MixReviewEvent]
    parent_version: int | None
    child_mix_id: UUID | None
    read_only: bool
    technical_ok: bool
    warnings: list[str]


@dataclass
class Context:
    row: TrackAMix
    run: TrackARun
    item: ResearchItem
    member: Member
    historical: bool


def _load(db: Session, account: Account, mid: UUID, output: UUID | None = None) -> Context:
    row = db.get(TrackAMix, mid)
    if row is None:
        raise HTTPException(404, "找不到混剪版本。")
    run = db.get_one(TrackARun, row.run_id)
    item, member = accessible_item(db, account, run.item_id)
    if item.project_id != row.project_id:
        raise HTTPException(404, "混剪版本不属于此项目。")
    if output is not None:
        # Same serialization point as preflight, routing and mix submission. This also
        # serializes selection changes between two different versions of one delivery.
        db.refresh(item, with_for_update=True)
        db.refresh(member, with_for_update={"read": True})
        db.refresh(row)
    if row.status != "waiting_review" or row.output_version_id is None:
        raise HTTPException(409, "成片尚未就绪。")
    historical = track_a.latest_preflight(db, item.id) != run
    if output is not None and (output != row.output_version_id or historical):
        raise HTTPException(409, "成片不匹配或已有更新的预检。请重新打开。")
    return Context(row, run, item, member, historical)


def _events(db: Session, row: TrackAMix, *, ancestors: bool = False) -> list[MixReviewEvent]:
    # Walk only this cut's ancestry. A second return must not hide an earlier issue,
    # and unrelated alternatives under the same preflight must never donate comments.
    query = select(RenderReview, TrackAMix.version).join(
        TrackAMix, RenderReview.mix_id == TrackAMix.id
    )
    if ancestors:
        columns = (TrackAMix.id, TrackAMix.parent_mix_id, TrackAMix.version)
        chain = (
            select(*columns)
            .where(
                TrackAMix.id == row.parent_mix_id,
                TrackAMix.run_id == row.run_id,
                TrackAMix.version < row.version,
            )
            .cte(recursive=True)
        )
        chain = chain.union_all(
            select(*columns).where(
                TrackAMix.id == chain.c.parent_mix_id,
                TrackAMix.run_id == row.run_id,
                TrackAMix.version < chain.c.version,
            )
        )
        query = query.join(chain, TrackAMix.id == chain.c.id)
    else:
        query = query.where(RenderReview.mix_id == row.id)
    rows = db.execute(query.order_by(TrackAMix.version, RenderReview.created_at, RenderReview.id))
    return [
        MixReviewEvent.model_validate(
            {**vars(event), **event.review_context, "source_version": version}
        )
        for event, version in rows
    ]


def _issues(events: list[MixReviewEvent]) -> set[UUID]:
    return {e.id for e in events if e.severity in ("change", "blocker")}


def _technical(db: Session, ctx: Context, store: StorageAdapter) -> tuple[bool, list[str]]:
    row = ctx.row
    try:
        clips = track_a.checked_stock(db, ctx.item, ctx.run)
        track_a_mix.read_preview(store, row)
    except HTTPException as exc:
        return False, [str(exc.detail)]
    categories = {c["asset_version_id"]: c["category_code"] for c in ctx.run.inventory}
    if any(categories.get(s["asset_version_id"]) != s["category_code"] for s in row.shots):
        return False, ["实际素材与已确认的分类不一致。"]
    if row.audio_version_id is not None and (
        not row.audio_rights
        or row.audio_version_id not in clips
        or clips[row.audio_version_id].duration_ms * FPS < row.frame_count * 1000
    ):
        return False, ["原声音轨与已确认的使用范围不匹配。"]
    return assess(
        ctx.run.segments,
        row.shots,
        row.actual_frames,
        row.frame_count,
        {str(k): v.duration_ms for k, v in clips.items()},
    )


def _sheet(db: Session, ctx: Context, store: StorageAdapter) -> MixReviewSheet:
    row = ctx.row
    parent = db.get_one(TrackAMix, row.parent_mix_id) if row.parent_mix_id else None
    chosen = track_a_mix.selected(db, row.run_id)
    ok, warnings = _technical(db, ctx, store)
    return MixReviewSheet(
        mix=track_a_mix.MixView.model_validate(row),
        events=_events(db, row),
        parent_events=_events(db, row, ancestors=True) if parent else [],
        parent_version=parent.version if parent else None,
        child_mix_id=track_a_mix.child(db, row.id),
        selected_output_version_id=chosen.output_version_id if chosen else None,
        selected_version=chosen.version if chosen else None,
        read_only=ctx.historical,
        technical_ok=ok,
        warnings=warnings,
    )


@router.get("/review")
def sheet(
    mix_id: UUID, db: DB, account: Account, response: Response, store: assets.Store
) -> MixReviewSheet:
    response.headers.update(PRIVATE)
    return _sheet(db, _load(db, account, mix_id), store)


def _shot(row: TrackAMix, start: int, end: int) -> int:
    elapsed = left = 0
    for shot in row.shots:
        elapsed += shot["frames"]
        right = (elapsed * 1000 + FPS - 1) // FPS
        if left <= start < end <= right:
            return shot["slot"]
        left = right
    raise HTTPException(422, "请选择同一段内的有效区间。跨段问题请分段标注。")


def _approve(sheet: MixReviewSheet, data: MixReviewRequest) -> None:
    if not sheet.technical_ok:
        raise HTTPException(409, "成片技术复核失败。请先处理文件或配片问题。")
    if data.reviewed_comment_ids != _issues(sheet.parent_events):
        raise HTTPException(409, "请逐项核对原版的返修批注。")
    pending = _issues(sheet.events)
    if pending and (not data.exception_reason or data.exception_comment_ids != pending):
        raise HTTPException(409, "存在未解决的问题。请退回或由管理员逐项核对并说明例外。")
    if not pending and data.exception_reason:
        raise HTTPException(422, "没有需要例外处理的批注。")


@router.post("/review")
def review(
    mix_id: UUID,
    data: MixReviewRequest,
    db: DB,
    account: Account,
    response: Response,
    store: assets.Store,
) -> MixReviewSheet:
    response.headers.update(PRIVATE)
    ctx = _load(db, account, mix_id, data.output_version_id)
    row, member = ctx.row, ctx.member
    if data.action != "comment":
        require_editor(member)
    if data.exception_reason and member.role != "admin":
        raise HTTPException(403, "例外通过需要项目管理员权限。")
    result = _sheet(db, ctx, store)
    fields = data.model_dump(exclude={"checks", "reviewed_comment_ids", "exception_comment_ids"})
    extra = {
        "checks": data.checks.model_dump() if data.checks else None,
        "reviewed_comment_ids": sorted(map(str, data.reviewed_comment_ids)),
        "exception_comment_ids": sorted(map(str, data.exception_comment_ids or ())),
    }
    for event in result.events:
        if event.request_key == data.request_key:
            if (
                event.actor_id != member.user_id
                or event.model_dump(include=set(fields)) != fields
                or event.model_dump(mode="json", include=set(extra)) != extra
            ):
                raise HTTPException(409, "请求编号已用于其他审核意见。")
            return result
    if row.review_decision:
        raise HTTPException(409, "该版本已有审核决定。请刷新记录。")
    number = None
    if data.action == "comment":
        number = _shot(row, data.at_ms, data.end_ms)
    else:
        if data.action == "changes_requested" and not _issues(result.events):
            raise HTTPException(409, "请先标注需修改或阻断的问题及其时间范围。")
        if data.action == "approved":
            _approve(result, data)
        row.review_decision = data.action

    entry = RenderReview(
        id=uuid4(),
        mix_id=row.id,
        actor_id=member.user_id,
        shot_number=number,
        review_context=extra,
        **fields,
    )
    db.add(entry)
    log_event(
        db,
        member,
        "track_a." + data.action,
        mix_id,
        request_key=str(data.request_key),
        review_id=str(entry.id),
        run_id=str(row.run_id),
        version=row.version,
        output_version_id=str(row.output_version_id),
        shot_number=number,
        exception=bool(data.exception_reason),
    )
    db.flush()
    result.events = _events(db, row)
    result.mix = track_a_mix.MixView.model_validate(row)
    return result


@router.post("/select")
def select_version(
    mix_id: UUID,
    data: SelectMix,
    db: DB,
    account: Account,
    response: Response,
    store: assets.Store,
) -> MixReviewSheet:
    response.headers.update(PRIVATE)
    ctx = _load(db, account, mix_id, data.output_version_id)
    row, member = ctx.row, ctx.member
    require_editor(member)
    if not data.confirmed:
        raise HTTPException(422, "请明确确认选用的成片版本。")
    if row.review_decision != "approved":
        raise HTTPException(409, "只有通过内容审核的版本可以选用。")
    result = _sheet(db, ctx, store)
    if not result.technical_ok:
        raise HTTPException(409, "成片或素材校验失败。请重新核对。")
    details = data.model_dump(mode="json", exclude={"confirmed", "request_key"})
    prior = db.scalar(
        select(AuditEvent).filter_by(
            action="track_a.selected", target_id=row.run_id, request_key=str(data.request_key)
        )
    )
    if prior:
        if prior.actor_id != member.user_id or prior.details != details or not row.selected:
            raise HTTPException(409, "此选片请求已失效。请刷新后核对。")
        return result
    if data.previous_selected_output_version_id != result.selected_output_version_id:
        raise HTTPException(409, "已选版本发生变化。请刷新后再次确认。")
    if row.selected:
        raise HTTPException(409, "此版本已被选定。")
    chosen = track_a_mix.selected(db, row.run_id)
    if chosen:
        chosen.selected = False
        db.flush()  # Clear the old unique selection in this transaction before claiming it.
    row.selected = True
    log_event(
        db, member, "track_a.selected", row.run_id, request_key=str(data.request_key), **details
    )
    db.flush()
    result.selected_output_version_id = row.output_version_id
    result.selected_version = row.version
    return result


@router.post("/revisions", status_code=202)
def revise(
    mix_id: UUID, data: ReviseMix, db: DB, account: Account, background: BackgroundTasks
) -> track_a_mix.MixView:
    ctx = _load(db, account, mix_id, data.output_version_id)
    row = ctx.row
    require_editor(ctx.member)
    if row.review_decision != "changes_requested":
        raise HTTPException(409, "请从已退回的版本发起返修。")
    targets = {
        event.shot_number for event in _events(db, row) if event.severity in ("blocker", "change")
    }
    patches = {change.slot: change for change in data.shots}
    if len(patches) != len(data.shots) or set(patches) != targets:
        raise HTTPException(422, "请仅提交有阻断或需修改批注的段落。每段提交一次。")

    # Build the full cut on the server: omitted shots cannot silently change. Require
    # renewed authorization for any soundtrack. An evidence text edit is not a repair.
    locked = []
    for shot in row.shots:
        original = track_a_mix.Pick(**{k: shot[k] for k in track_a_mix.Pick.model_fields})
        patch = patches.get(original.slot)
        if patch == original and row.audio_version_id == data.audio_version_id:
            raise HTTPException(422, f"第 {original.slot} 段没有实际更改素材、入点或音源。")
        locked.append(patch or original)
    request = track_a_mix.MixRequest(
        **data.model_dump(exclude={"shots", "output_version_id"}), shots=locked
    )
    return track_a_mix.submit(
        db, ctx.run, ctx.item, ctx.member, request, background, parent_mix_id=row.id
    )
