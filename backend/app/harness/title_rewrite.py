"""An explicit text-only request, then a separate human decision on one candidate."""

import logging
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import projects, titles
from app.auth import DB, Access, log_event, require_editor
from app.harness import paid
from app.integrations import title_generation as gen
from app.integrations import title_ranking as rank
from app.integrations import title_rewrite as provider
from app.integrations import titles as rules
from app.integrations.video_analysis import CreativeAIError
from app.models import Project, TitleCandidate, TitleResource, TitleRewrite, now
from app.title_production import LIVE, REWRITE_VERSION, rewrite_snapshot
from app.title_schema import Input

router = APIRouter(
    prefix="/projects/{project_id}/titles/candidates/{candidate_id}/rewrites", tags=["titles"]
)
logger = logging.getLogger(__name__)
type Direction = Literal["natural", "scene", "contrast", "story"]


class RewriteStart(Input):
    direction: Direction
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider: str
    model: str
    reserve_cents: int = Field(strict=True, gt=0)
    confirmed: StrictBool
    request_id: UUID


class RewriteDecision(Input):
    action: Literal["accept", "discard"]
    was_selected: StrictBool
    confirmed: StrictBool


class RewriteView(BaseModel):
    id: UUID
    request_id: UUID
    direction: Direction
    status: str
    text: str | None
    issues: list[str]
    warnings: list[str]
    error: str | None
    model: str
    created_at: datetime
    charge_id: UUID | None
    result_candidate_id: UUID | None
    stale: bool


class RewritePreview(BaseModel):
    configured: bool
    provider: str
    model: str
    reserve_cents: int
    digest: str
    context: dict
    runs: list[RewriteView]
    blockers: list[str]
    budget: projects.Summary


def _blockers(
    db: Session, project: Project, row: TitleCandidate, context: dict, config
) -> list[str]:
    # Rewrites cannot change the tags or the reference.
    issues = rules.blockers(".", row.hashtags, project.banned_words)
    issues.extend(gen.product_issues(project.product, "", row.hashtags, project.conflicting_terms))
    ref = titles._reference(db, project.id, row.reference_id)
    if ref and titles._conflict(project, ref.product_id):
        issues.append("参考商品与项目不符。")
    if issues:
        return ["请先人工更正标签或参考。", *issues]
    if not context["evidence"]:
        return ["没有可用的片段依据。请核对口播、画面描述或分镜。"]
    if config and config.configured:
        try:
            provider.preflight(context, config)
        except CreativeAIError as exc:
            return [str(exc)]
    return []


def _checks(
    db: Session, project: Project, row: TitleCandidate, text: str
) -> tuple[list[str], list[str]]:
    issues = rules.blockers(text, row.hashtags, project.banned_words)
    issues.extend(
        gen.product_issues(project.product, text, row.hashtags, project.conflicting_terms)
    )
    ref = titles._reference(db, project.id, row.reference_id)
    if ref and titles._conflict(project, ref.product_id):
        issues.append("参考商品与项目不符。请更换参考。")
    k = rules.normalize(text)
    existing = set(
        db.scalars(
            select(TitleCandidate.normalized).where(
                TitleCandidate.project_id == project.id, TitleCandidate.status.in_(LIVE)
            )
        )
    )
    history = set(
        db.scalars(titles._resources(project.id).with_only_columns(TitleResource.normalized))
    )
    if k in existing or k in history or k == row.normalized:
        issues.append("与原稿、当前候选或历史标题重复。请改写。")
    similar = rank.similar_warnings([k], existing | history)
    return issues, ["与现有文案表述相近。请核对。"] if similar else []


def _view(
    db: Session, project: Project, row: TitleCandidate, run: TitleRewrite, digest: str
) -> RewriteView:
    issues, warnings = [], []
    if run.status == "waiting_review" and run.text:
        issues, warnings = _checks(db, project, row, run.text)
    return RewriteView(
        id=run.id,
        request_id=run.request_key,
        direction=run.direction,
        status="superseded" if not digest and run.status == "waiting_review" else run.status,
        text=run.text,
        issues=issues,
        warnings=warnings,
        error=run.error,
        model=run.model,
        created_at=run.created_at,
        charge_id=run.charge_id,
        result_candidate_id=run.result_candidate_id,
        stale=run.status in {"queued", "running", "waiting_review"} and run.digest != digest,
    )


@router.get("")
def preview(candidate_id: UUID, db: DB, member: Access, response: Response) -> RewritePreview:
    require_editor(member)
    response.headers["Cache-Control"] = "private, no-store"
    budget = projects.read_summary(db, member)
    project = db.get_one(Project, member.project_id)
    row = db.scalar(
        select(TitleCandidate).where(
            TitleCandidate.id == candidate_id, TitleCandidate.project_id == project.id
        )
    )
    if not row:
        raise HTTPException(404, "找不到该项目候选。")
    target = titles._deliveries(db, project, row.output_version_id).get(row.output_version_id)
    editable = target and row.status in LIVE
    config = provider.settings() if editable else None
    runs = list(
        db.scalars(
            select(TitleRewrite)
            .where(TitleRewrite.project_id == project.id, TitleRewrite.candidate_id == row.id)
            .order_by(TitleRewrite.created_at.desc())
        )
    )
    if editable:
        context, digest = rewrite_snapshot(project, row, target)
    else:
        context = (
            runs[0].context
            if runs
            else dict(
                title=row.title,
                tags=row.hashtags,
                product=project.product,
                evidence=[],
                forbidden=[],
            )
        )
        digest = ""
    return RewritePreview(
        configured=bool(config and config.configured),
        provider=config.provider if config else "",
        model=config.name if config else "",
        reserve_cents=config.reserve_cents if config else 0,
        digest=digest,
        context=context,
        runs=[_view(db, project, row, r, digest) for r in runs],
        blockers=_blockers(db, project, row, context, config) if editable else ["旧版仅供回看。"],
        budget=budget,
    )


def dispatch(run_id: UUID) -> None:
    from app.workers.tasks import rewrite_title

    try:
        rewrite_title.apply_async(args=[str(run_id)], retry=False)
    except Exception:
        logger.warning("Title rewrite %s remains queued. Check broker availability.", run_id)


@router.post("", status_code=202)
def start(
    candidate_id: UUID, data: RewriteStart, background: BackgroundTasks, db: DB, member: Access
) -> RewriteView:
    require_editor(member)
    if not data.confirmed:
        raise HTTPException(422, "请先确认外发范围、模型和本次预留。")
    projects.budget_row(db, member.project_id)
    project = titles._edit(db, member)
    paid.lock_editor(db, project.id, member.user_id)
    fields = dict(
        candidate_id=candidate_id,
        actor_id=member.user_id,
        direction=data.direction,
        digest=data.digest,
        provider=data.provider,
        model=data.model,
        reserve_cents=data.reserve_cents,
    )
    previous = db.scalar(
        select(TitleRewrite).where(
            TitleRewrite.project_id == project.id, TitleRewrite.request_key == data.request_id
        )
    )
    if previous:
        if any(getattr(previous, k) != v for k, v in fields.items()):
            raise HTTPException(409, "请求编号已用于不同的标题改写授权。")
        row = db.get_one(TitleCandidate, candidate_id)
        current = titles._deliveries(db, project, row.output_version_id).get(row.output_version_id)
        digest = (
            rewrite_snapshot(project, row, current)[1] if current and row.status in LIVE else ""
        )
        return _view(db, project, row, previous, digest)
    row = titles._active(db, project.id, candidate_id)
    target = titles._target(db, project, row.output_version_id)
    context, digest = rewrite_snapshot(project, row, target)
    config = provider.settings()
    paid.check_quote(config, data.provider, data.model, data.reserve_cents)
    if digest != data.digest:
        raise HTTPException(409, "标题或成片资料已变更。请重新查看外发内容。")
    if blockers := _blockers(db, project, row, context, config):
        raise HTTPException(422, " ".join(blockers))
    if db.scalar(
        select(TitleRewrite.id)
        .where(
            TitleRewrite.project_id == project.id,
            TitleRewrite.candidate_id == row.id,
            TitleRewrite.status == "waiting_review",
        )
        .limit(1)
    ):
        raise HTTPException(409, "请先采纳或弃用当前待审改写。")
    paid.ensure_idle(db, project.id, TitleRewrite)
    run = TitleRewrite(
        id=uuid4(),
        project_id=project.id,
        request_key=data.request_id,
        skill_version=REWRITE_VERSION,
        context=context,
        status="queued",
        **fields,
    )
    run.reservation_id = projects.reserve(
        db, member, f"title_rewrite:{run.id}", run.reserve_cents, kind="title_rewrite"
    ).id
    db.add(run)
    log_event(
        db,
        member,
        "title_rewrite.authorized",
        run.id,
        candidate_id=str(row.id),
        output=str(row.output_version_id),
        direction=data.direction,
        digest=digest,
        model=run.model,
        provider=run.provider,
        reserve_cents=run.reserve_cents,
        allow_external=True,
    )
    db.flush()
    background.add_task(dispatch, run.id)
    return _view(db, project, row, run, digest)


def execute(db: Session, run_id: UUID) -> None:
    def prepare(run: TitleRewrite):
        config = provider.settings()
        paid.check_quote(config, run.provider, run.model, run.reserve_cents)
        project = db.get_one(Project, run.project_id, with_for_update={"key_share": True})
        row = titles._active(db, project.id, run.candidate_id)
        target = titles._target(db, project, row.output_version_id)
        context, digest = rewrite_snapshot(project, row, target)
        if (
            digest != run.digest
            or context != run.context
            or run.skill_version != REWRITE_VERSION
            or _blockers(db, project, row, context, config)
        ):
            raise HTTPException(409, "改写资料或授权已变更。请重新确认。")
        direction = run.direction
        return lambda: provider.generate(context, direction, config), _validate

    def save(run: TitleRewrite, text: str):
        run.text = text

    paid.execute(db, TitleRewrite, run_id, prepare, save)


def _validate(raw: dict) -> str:
    title = raw.get("title")
    if (
        set(raw) != {"title"}
        or not isinstance(title, str)
        or not 1 <= len(title.strip()) <= 160
        or any(ord(c) < 32 for c in title)
    ):
        raise ValueError
    return title.strip()


def recover(db: Session) -> list[UUID]:
    return paid.recover(db, TitleRewrite, now())


@router.post("/{run_id}/decision")
def decide(
    candidate_id: UUID, run_id: UUID, data: RewriteDecision, db: DB, member: Access
) -> RewriteView:
    if not data.confirmed:
        raise HTTPException(422, "请确认本次审核操作。")
    project = titles._edit(db, member)
    run = db.scalar(
        select(TitleRewrite).where(
            TitleRewrite.project_id == project.id,
            TitleRewrite.id == run_id,
            TitleRewrite.candidate_id == candidate_id,
        )
    )
    if not run:
        raise HTTPException(404, "找不到该标题的改写请求。")
    if run.status != "waiting_review" or not run.text:
        raise HTTPException(409, "该改写没有待审结果。请刷新。")
    row = db.get_one(TitleCandidate, candidate_id)
    if data.action == "discard":
        run.status = "discarded"
    else:
        row = titles._active(db, project.id, candidate_id)
        target = titles._target(db, project, row.output_version_id)
        context, digest = rewrite_snapshot(project, row, target)
        if (
            digest != run.digest
            or context != run.context
            or data.was_selected != (row.status == "selected")
        ):
            raise HTTPException(409, "原稿、选用状态或成片资料已变更。请重新确认。")
        issues, _ = _checks(db, project, row, run.text)
        if issues:
            raise HTTPException(422, " ".join(issues))
        revised = target.candidate(
            id=uuid4(),
            project_id=project.id,
            actor_id=member.user_id,
            source="ai",
            version=row.version + 1,
            previous_id=row.id,
            reference_id=row.reference_id,
            title=run.text,
            hook_family=gen.classify(run.text),
            hashtags=row.hashtags,
            reason=f"AI 创意改写 · {run.model} · 人工采纳",
            edit_id=row.edit_id,
            note=row.note,
            generation=row.generation,
            evidence=" / ".join(context["evidence"]),
        )
        row.status = "superseded"
        db.add(revised)
        db.flush()
        run.result_candidate_id, run.status = revised.id, "confirmed"
        log_event(
            db,
            member,
            "titles.saved",
            revised.id,
            version=revised.version,
            output=str(row.output_version_id),
            rewrite_id=str(run.id),
        )
    run.confirmed_by, run.confirmed_at = member.user_id, now()
    log_event(
        db,
        member,
        "title_rewrite." + run.status,
        run.id,
        candidate_id=str(candidate_id),
        result_candidate_id=str(run.result_candidate_id) if run.result_candidate_id else None,
    )
    return _view(db, project, row, run, run.digest)
