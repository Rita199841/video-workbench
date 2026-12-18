"""Explicit G2 timeline drafts. A local picture preview never starts a render."""

import logging
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import assets
from app.auth import DB, Account, log_event, require_editor
from app.harness import paid, render_audio, render_reviews, renders
from app.harness.analysis_schema import Approval, Input, Timestamp
from app.harness.edit_plan import EditPlan, sample_key
from app.integrations import shot_picture
from app.integrations.media_prep import sha256_file
from app.integrations.storage import StorageAdapter
from app.media_response import PRIVATE, checked_copy, media_response
from app.models import Member, RenderEdit, RenderReview, RenderRun, now

router = APIRouter(prefix="/renders/{rid}/edits", tags=["render-edits"])


class Proposal(EditPlan):
    output_version_id: UUID
    request_key: UUID
    comment_id: UUID


class Receipt(Input):
    sha256: str
    size: int
    summary: str
    source_sha256: str
    engine: str
    focus: list[float] | None


class Draft(Input):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    actor_id: UUID
    render_id: UUID
    comment_id: UUID
    output_version_id: UUID
    status: str
    payload: EditPlan
    sample: Receipt | None
    created_at: Timestamp


class Confirm(Input):
    output_version_id: UUID
    request_key: UUID
    confirmed: Approval
    sample_sha256: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    soundtrack: render_audio.Soundtrack | None = None


def _patch(edit):
    return {
        "edit_id": str(edit.id),
        "comment_id": str(edit.comment_id),
        "output_version_id": str(edit.output_version_id),
        "sample_sha256": edit.sample["sha256"] if edit.sample else None,
    }


def _preflight(db, base, edit):
    parent = renders._parent(db, base.storyboard_id)
    snapshot = renders._snapshot(
        db,
        parent,
        base.script_version_id,
        base,
        _patch(edit),
        base.inputs.get("soundtrack"),
        draft=edit,
    )
    for key, receipt in snapshot["sources"].items():
        if key in base.inputs["sources"] and receipt != base.inputs["sources"][key]:
            raise HTTPException(409, "原片版本已变更。")
    return snapshot


def _get(db, base, eid):
    edit = db.get(RenderEdit, eid)
    if not edit or edit.render_id != base.id or edit.output_version_id != base.output_version_id:
        raise HTTPException(404, "找不到当前版本草稿。")
    return edit


@router.get("")
def drafts(rid: UUID, db: DB, account: Account, response: Response, offset: int = 0) -> list[Draft]:
    base, member = render_reviews._load(db, account, rid)
    require_editor(member)
    response.headers.update(PRIVATE)
    return list(
        db.scalars(
            select(RenderEdit)
            .filter_by(render_id=rid, output_version_id=base.output_version_id)
            .order_by(RenderEdit.created_at.desc(), RenderEdit.id.desc())
            .offset(max(offset, 0))
            .limit(20)
        )
    )


@router.post("", status_code=201)
def save(rid: UUID, data: Proposal, db: DB, account: Account, background: BackgroundTasks) -> Draft:
    base, member = render_reviews._load(db, account, rid, True)
    require_editor(member)
    if (
        base.review_decision != "changes_requested"
        or data.output_version_id != base.output_version_id
    ):
        raise HTTPException(409, "请从已退回的成片版本另存草稿。")
    payload = data.model_dump(
        mode="json", exclude={"output_version_id", "comment_id", "request_key"}
    )
    prior = db.scalar(select(RenderEdit).filter_by(render_id=rid, request_key=data.request_key))
    if prior:
        if (
            prior.comment_id != data.comment_id
            or prior.actor_id != member.user_id
            or prior.payload != payload
        ):
            raise HTTPException(409, "请求编号已用于其他草稿。")
        return Draft.model_validate(prior)
    if renders.child(db, rid):
        raise HTTPException(409, "此版本已有返修任务。")
    edit = RenderEdit(
        id=uuid4(),
        render_id=rid,
        output_version_id=data.output_version_id,
        actor_id=member.user_id,
        comment_id=data.comment_id,
        request_key=data.request_key,
        payload=payload,
        status="queued" if data.picture else "ready",
    )
    _preflight(db, base, edit)
    db.add(edit)
    log_event(
        db,
        member,
        "render.edit_saved",
        edit.id,
        render_id=str(rid),
        comment_id=str(data.comment_id),
        request_key=str(data.request_key),
        picture=bool(data.picture),
    )
    db.flush()
    result = Draft.model_validate(edit)
    if data.picture:
        db.commit()
        background.add_task(enqueue, result.id)
    return result


def _copy(store, pid, edit, target=None):
    if edit.status != "ready" or not edit.sample:
        raise HTTPException(409, "样片尚未就绪。")
    try:
        checked_copy(
            store, sample_key(pid, edit.id), edit.sample["size"], edit.sample["sha256"], target
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(409, "样片缺失或校验失败。请重新生成。") from exc


@router.get(
    "/{eid}/video", response_class=Response, responses={200: {"content": {"video/mp4": {}}}}
)
def preview(
    rid: UUID, eid: UUID, request: Request, db: DB, account: Account, store: assets.Store
) -> Response:
    base, member = render_reviews._load(db, account, rid)
    require_editor(member)
    inherited = next(
        (r for r in base.inputs.get("pictures", {}).values() if r["id"] == str(eid)), None
    )
    if inherited:
        edit = db.get(RenderEdit, eid)
        if (
            not edit
            or not edit.sample
            or edit.sample["sha256"] != inherited["sha256"]
            or db.get_one(RenderRun, edit.render_id).project_id != base.project_id
        ):
            raise HTTPException(409, "原样片版本不一致。")
    else:
        edit = _get(db, base, eid)
    return media_response(request, lambda out: _copy(store, base.project_id, edit, out))


@router.post("/{eid}/confirm", status_code=202)
def confirm(
    rid: UUID,
    eid: UUID,
    data: Confirm,
    db: DB,
    account: Account,
    background: BackgroundTasks,
    store: assets.Store,
) -> renders.RenderView:
    base, member = render_reviews._load(db, account, rid, True)
    require_editor(member)
    edit = _get(db, base, eid)
    patch = _patch(edit)
    if (
        edit.status != "ready"
        or data.output_version_id != base.output_version_id
        or base.review_decision != "changes_requested"
        or data.sample_sha256 != patch["sample_sha256"]
    ):
        raise HTTPException(409, "请核对退回版本和样片摘要。")
    if edit.payload.get("picture"):
        _copy(store, base.project_id, edit)
    parent = renders._parent(db, base.storyboard_id, lock=True)
    start = renders.RenderStart(
        request_key=data.request_key,
        script_version_id=base.script_version_id,
        confirmed=data.confirmed,
        soundtrack=data.soundtrack,
    )
    return renders.submit(db, member, parent, start, background, store, base, patch)


def enqueue(eid: UUID):
    from app.workers.tasks import edit_picture

    try:
        edit_picture.apply_async(args=[str(eid)], retry=False)
    except Exception:
        logging.getLogger(__name__).warning("Picture %s awaits dispatch recovery.", eid)


def _actor(base, edit):
    return Member(project_id=base.project_id, user_id=edit.actor_id)


def _failed(db, edit):
    base = db.get_one(RenderRun, edit.render_id)
    edit.status = "failed"
    log_event(db, _actor(base, edit), "render.picture_failed", edit.id)


def execute(db: Session, store: StorageAdapter, eid: UUID):
    claim = db.execute(
        update(RenderEdit)
        .where(RenderEdit.id == eid, RenderEdit.status == "queued")
        .values(status="running", started_at=now())
    )
    if not claim.rowcount:
        db.rollback()
        return
    db.commit()
    saved = False
    try:
        edit = db.get_one(RenderEdit, eid)
        base = db.get_one(RenderRun, edit.render_id)
        pid = base.project_id
        paid.lock_editor(db, pid, edit.actor_id)
        if renders._age(edit.created_at) >= renders.QUEUE_TTL or renders.child(db, base.id):
            raise ValueError("expired")
        snapshot = _preflight(db, base, edit)
        idx = db.get_one(RenderReview, edit.comment_id).shot_number - 1
        shots = snapshot["shots"]
        shot = shots[idx]
        start = sum(s["duration_ms"] for s in shots[:idx])
        _, version = assets.preview_version(db, UUID(shot["asset_version_id"]))
        original = (version.storage_key, version.size_bytes, version.sha256)
        feedback = edit.payload["picture"]
        key = sample_key(pid, eid)
        db.commit()
        with TemporaryDirectory(prefix="picture-edit-") as folder:
            source, target = Path(folder) / "original.mp4", Path(folder) / "sample.mp4"
            with source.open("xb") as out:
                checked_copy(store, *original, out)
            result = shot_picture.generate(
                source, target, shot["duration_ms"], feedback, start_ms=start
            )
            size = target.stat().st_size
            assets.check_upload_size(size)
            digest = sha256_file(target)
            with target.open("rb") as stream:
                store.put(key, stream)
                saved = True
            checked_copy(store, key, size, digest)
        edit = db.get_one(RenderEdit, eid, with_for_update=True, populate_existing=True)
        base = db.get_one(RenderRun, edit.render_id)
        paid.lock_editor(db, pid, edit.actor_id)
        if (
            edit.status != "running"
            or renders.child(db, base.id)
            or snapshot != _preflight(db, base, edit)
        ):
            raise ValueError("stale")
        edit.status = "ready"
        edit.sample = dict(result, sha256=digest, size=size, source_sha256=original[2])
        log_event(
            db, _actor(base, edit), "render.picture_ready", eid, sha256=digest, provider_requests=0
        )
        db.commit()
    except Exception:
        db.rollback()
        edit = db.get(RenderEdit, eid, with_for_update=True, populate_existing=True)
        if edit and edit.status == "running":
            _failed(db, edit)
        discard = saved and (not edit or edit.status != "ready")
        db.commit()
        if discard:
            store.delete(key)


def recover(db: Session):
    pending = []
    rows = db.scalars(
        select(RenderEdit)
        .where(
            (
                (RenderEdit.status == "queued")
                & (RenderEdit.created_at < now() - timedelta(minutes=1))
            )
            | (
                (RenderEdit.status == "running")
                & (RenderEdit.started_at < now() - timedelta(minutes=10))
            )
        )
        .with_for_update(skip_locked=True)
    )
    for row in rows:
        if row.status == "running" or renders._age(row.created_at) >= renders.QUEUE_TTL:
            _failed(db, row)
        else:
            pending.append(row.id)
    db.commit()
    return pending
