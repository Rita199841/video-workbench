"""Shared title library. Selection here is explicitly scoped to a reviewed output, before G3."""

import json
from collections import Counter
from hashlib import sha256
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app import title_production as production
from app import title_schema as schema
from app.auth import DB, Access, log_event, require_editor
from app.integrations import title_generation as gen
from app.integrations import title_ranking as rank
from app.integrations import titles as rules
from app.models import (
    Member,
    Project,
    PublishPlan,
    RenderRun,
    ResearchItem,
    ScriptVersion,
    StoryboardRun,
    TitleBatch,
    TitleCandidate,
    TitleResource,
    TitleRewrite,
    TrackAMix,
    TrackARun,
    now,
)
from app.title_production import LIVE, Delivery, family_for
from app.title_production import resource as _resource

router = APIRouter(prefix="/projects/{project_id}/titles", tags=["titles"])


def _deliveries(
    db: Session, project: Project, output: UUID | None = None, *, history: bool = False
) -> dict[UUID, Delivery]:
    """Only the title library and CSV reader may include historical G2 outputs."""
    newer = aliased(TrackARun)
    superseded = (
        select(newer.id)
        .where(newer.item_id == TrackARun.item_id, newer.version > TrackARun.version)
        .exists()
    )
    bound = (
        select(PublishPlan.id)
        .where(
            PublishPlan.project_id == project.id,
            PublishPlan.output_version_id == TrackAMix.output_version_id,
        )
        .exists()
    )
    mixes = (
        select(TrackAMix, TrackARun, superseded)
        .join(TrackARun, TrackAMix.run_id == TrackARun.id)
        .join(ResearchItem, ResearchItem.id == TrackARun.item_id)
        .where(
            TrackAMix.project_id == project.id,
            ResearchItem.project_id == project.id,
            TrackAMix.review_decision == "approved",
            (TrackAMix.selected | bound) if history else (TrackAMix.selected & ~superseded),
        )
        .order_by(TrackAMix.created_at.desc())
    )
    root = aliased(RenderRun)
    renders = (
        select(RenderRun, ScriptVersion, StoryboardRun.brief)
        .join(ScriptVersion, ScriptVersion.id == RenderRun.script_version_id)
        .join(StoryboardRun, StoryboardRun.id == ScriptVersion.run_id)
        .join(root, root.id == RenderRun.root_delivery_task_id)
        .where(
            RenderRun.project_id == project.id,
            root.project_id == project.id,
            StoryboardRun.project_id == project.id,
            StoryboardRun.id == RenderRun.storyboard_id,
            StoryboardRun.status == "confirmed",
            RenderRun.output_version_id == root.selected_output_version_id,
            RenderRun.review_decision == "approved",
        )
        .order_by(RenderRun.created_at.desc())
    )
    if output is not None:
        mixes = mixes.where(TrackAMix.output_version_id == output)
        renders = renders.where(RenderRun.output_version_id == output)
    items = {}
    claims = [f"项目卖点 · {claim}" for claim in project.claims]
    for mix, run, outdated in db.execute(mixes):
        historical = outdated or not mix.selected
        segments = []
        lines = []
        # Slots, not list positions, identify attribution after an edit.
        by_slot = {segment["slot"]: segment for segment in run.segments}
        for shot in mix.shots:
            slot, asset = shot["slot"], shot["asset_version_id"]
            line = by_slot.get(slot)
            if line is None:
                lines.append(f"A 线第{slot}段 · 配片 {asset[:8]} · 无对应拆解。未提取卖点")
                continue
            source = f"A 线第{slot}段 · {line['role']} · 配片 {asset[:8]}"
            segments.append(
                {
                    "slot": slot,
                    "source": source,
                    "category": shot["category_code"],
                    "asset_version_id": asset,
                    "text": line["text"],
                    "role": line["role"],
                    "visual": line["visual"],
                    "subtitle": "",
                    "claims": gen.matched_claims(
                        project.claims, line["text"], line["visual"], line.get("why_effective", "")
                    ),
                    "claim_source": "拆解片段匹配的项目卖点",
                }
            )
            lines.append(f"{source} · {shot['category_code']} · {line['text']} · {line['visual']}")
        oid = mix.output_version_id
        points = gen.extract_points(
            project.product, project.claims, segments, project.conflicting_terms
        )
        items[oid] = Delivery(
            schema.TitleOutput(
                line="A",
                historical=historical,
                label=("历史交付 · " if historical else "")
                + f"A 线 · 预检 v{run.version} · 混剪 v{mix.version} · {str(oid)[:8]}",
                output_version_id=oid,
                evidence=lines + claims,
                points=points,
            ),
            source_version=f"拆解 v{run.version} · 混剪 v{mix.version} · {oid}",
            points=points,
            mix_id=mix.id,
        )
    for render, script, brief in db.execute(renders):
        segments = []
        lines = []
        # Each final shot already contains its own purpose and evidence. Splits and
        # merges need not map to a single positional entry in the locked script.
        for n, shot in enumerate(render.inputs["shots"], 1):
            # A revision may replace a subtitle, the spoken line and/or the selected asset.
            # Use only the final fields for those. Do not revive discarded script text.
            asset = shot["asset_version_id"]
            source = f"B 线分镜 {n} · 锁稿 v{script.version} · 配片 {asset[:8]}"
            segments.append(
                {
                    "slot": n,
                    "source": source,
                    "category": "",
                    "asset_version_id": asset,
                    "text": shot["voiceover"],
                    "subtitle": shot["subtitle"],
                    "visual": shot["visual"],
                    "role": shot.get("purpose", ""),
                    "claims": shot.get("claims", []),
                    "audience": brief.get("audience", ""),
                }
            )
            words = dict.fromkeys((shot["subtitle"], shot["voiceover"], shot["visual"]))
            lines.append(f"{source} · " + " · ".join(t for t in words if t))
        oid = render.output_version_id
        points = gen.extract_points(
            project.product, project.claims, segments, project.conflicting_terms
        )
        items[oid] = Delivery(
            schema.TitleOutput(
                line="B",
                label=f"B 线 · 复刻 v{render.delivery_version} · {str(oid)[:8]}",
                output_version_id=oid,
                evidence=lines + claims,
                points=points,
            ),
            source_version=f"锁稿 v{script.version} · 复刻 v{render.delivery_version} · {oid}",
            points=points,
            render_id=render.id,
        )
    return items


def _edit(db: Session, member: Member) -> Project:
    require_editor(member)
    # Serialize writes across two editors (including imports with the same fingerprint).
    # FOR NO KEY UPDATE still permits concurrent FK checks for A-line review events.
    project = db.get_one(Project, member.project_id, with_for_update={"key_share": True})
    db.refresh(member, with_for_update={"read": True})
    require_editor(member)
    return project


def _target(db: Session, project: Project, output: UUID) -> Delivery:
    # A can be re-selected or superseded by another preflight. Acquire the same lock as
    # review before checking again. A B approval is terminal and its root cannot be changed.
    db.scalar(
        select(ResearchItem.id)
        .join(TrackARun, TrackARun.item_id == ResearchItem.id)
        .join(TrackAMix, TrackAMix.run_id == TrackARun.id)
        .where(ResearchItem.project_id == project.id, TrackAMix.output_version_id == output)
        .with_for_update(of=ResearchItem)
    )
    return _read_target(db, project, output)


def _read_target(db: Session, project: Project, output: UUID) -> Delivery:
    item = _deliveries(db, project, output).get(output)
    if not item:
        raise HTTPException(409, "请刷新并选择本项目当前已通过审核、已选定的成片。")
    return item


def _resources(pid: UUID, kind: str = "history"):
    return select(TitleResource).where(TitleResource.project_id == pid, TitleResource.kind == kind)


def _conflict(project: Project, product: str) -> bool:
    key = rules.normalize(product)
    return key != rules.normalize(project.product) and key in {
        rules.normalize(t) for t in project.conflicting_terms
    }


def _view(row: TitleCandidate, project: Project, ref: TitleResource | None) -> schema.CandidateView:
    result = schema.CandidateView.model_validate(row)
    result.hook_family = family_for(row.title, row.hook_family)
    result.blockers = rules.blockers(row.title, row.hashtags, project.banned_words)
    result.blockers.extend(
        gen.product_issues(project.product, row.title, row.hashtags, project.conflicting_terms)
    )
    if ref:
        result.reference = schema.Reference(**_resource(ref))
        if _conflict(project, ref.product_id):
            result.blockers.append("参考商品与项目不符。请更换参考。")
        elif ref.product_id != project.product:
            result.warnings.append("外部商品编号或缺失的编号需要人工核对。")
    return result


def _saved_view(
    db: Session, row: TitleCandidate, project: Project, ref: TitleResource | None
) -> schema.CandidateView:
    db.flush()
    result = _view(row, project, ref)
    outputs = _deliveries(db, project)
    statuses = list(
        db.scalars(
            select(TitleCandidate.status).where(
                TitleCandidate.project_id == project.id,
                TitleCandidate.output_version_id.in_(outputs.keys()),
                TitleCandidate.normalized == row.normalized,
                TitleCandidate.status.in_(LIVE),
            )
        )
    )
    result.uses = statuses.count("selected")
    original = db.scalar(
        _resources(project.id).where(TitleResource.normalized == row.normalized).limit(1)
    )
    _warn(result, len(statuses), original is not None)
    return result


def _warn(view: schema.CandidateView, count: int, original: bool) -> None:
    if count > 1:
        view.warnings.append("当前候选中有重复文案。")
    if original:
        view.warnings.append("与历史文案相同。建议结合成片改写。")


@router.get("")
def library(db: DB, member: Access, response: Response) -> schema.TitleLibrary:
    response.headers["Cache-Control"] = "private, no-store"
    pid = member.project_id
    project = db.get_one(Project, pid)
    outputs = _deliveries(db, project, history=True)
    current = {oid for oid, delivery in outputs.items() if not delivery.view.historical}
    rows = list(
        db.scalars(
            select(TitleCandidate)
            .where(TitleCandidate.project_id == pid)
            .order_by(TitleCandidate.created_at.desc(), TitleCandidate.id)
        )
    )
    live = [r for r in rows if r.output_version_id in current and r.status in LIVE]
    copies = Counter(r.normalized for r in live)
    used = Counter(r.normalized for r in live if r.status == "selected")
    refs = {
        r.id: r
        for r in db.scalars(
            _resources(pid).where(
                TitleResource.id.in_(
                    select(TitleCandidate.reference_id).where(TitleCandidate.project_id == pid)
                )
            )
        )
    }
    counts = dict(
        db.execute(
            select(TitleResource.product_id, func.count())
            .where(TitleResource.project_id == pid, TitleResource.kind == "history")
            .group_by(TitleResource.product_id)
        ).all()
    )
    originals = (
        set(
            db.scalars(
                select(TitleResource.normalized).where(
                    TitleResource.project_id == pid, TitleResource.kind == "history"
                )
            )
        )
        if rows
        else set()
    )
    similarity = rank.similar_warnings(list(copies), originals) if copies else {}
    candidates = []
    for row in rows:
        item = _view(row, project, refs.get(row.reference_id))
        item.uses = used[row.normalized]
        if row.output_version_id not in current:
            item.blockers.append("已更换成片或预检。原交付仅可查看和导出。")
        _warn(item, copies[row.normalized], row.normalized in originals)
        if row.normalized in similarity:
            item.warnings.append(similarity[row.normalized])
        candidates.append(item)
    patterns = [schema.Pattern(**_resource(r)) for r in db.scalars(_resources(pid, "patterns"))]
    tags = [schema.Tag(**_resource(r)) for r in db.scalars(_resources(pid, "tags"))]
    return schema.TitleLibrary(
        outputs=[d.view for d in outputs.values()],
        products=sorted(counts),
        stats=schema.TitleStats(
            history=sum(counts.values()),
            patterns=len(patterns),
            tags=len(tags),
            pairs=len(live),
            distinct=len(copies),
        ),
        candidates=candidates,
        patterns=patterns,
        tags=tags,
    )


@router.get("/history")
def history(
    db: DB,
    response: Response,
    member: Access,
    q: schema.Line = "",
    family: schema.Family | None = None,
    product_id: schema.Short | None = None,
    sort: Literal["gmv", "views", "ctr"] = "gmv",
    offset: int = Query(0, ge=0, le=10**8),
    limit: int = Query(30, ge=1, le=100),
) -> schema.TitleHistory:
    response.headers["Cache-Control"] = "private, no-store"
    query = _resources(member.project_id)
    if product_id is not None:
        query = query.where(TitleResource.product_id == product_id)
    if q:
        query = query.where(TitleResource.search_text.contains(rules.normalize(q), autoescape=True))
    if family:
        # Before 0013 a project could have imported history with no valid family.
        legacy = db.execute(
            query.where(TitleResource.family.is_(None)).with_only_columns(
                TitleResource.id, TitleResource.fields
            )
        )
        inferred = [
            key
            for key, fields in legacy
            if family_for(fields["title"], fields["hook_family"]) == family
        ]
        query = query.where((TitleResource.family == family) | TitleResource.id.in_(inferred))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    result = db.scalars(
        query.order_by(TitleResource.fields[sort].as_float().desc().nulls_last(), TitleResource.id)
        .offset(offset)
        .limit(limit)
    )
    return schema.TitleHistory(
        total=total, items=[schema.Reference(**_resource(r)) for r in result]
    )


def _search_text(fields: dict, family: str | None) -> str:
    return rules.normalize(
        " ".join(
            [
                fields.get("title", ""),
                fields.get("title_id", ""),
                family or "",
                fields.get("source_video_id", ""),
                *fields.get("hashtags", []),
            ]
        )
    )


@router.post("/history/{reference_id}/family")
def set_family(
    reference_id: UUID, data: schema.SetFamily, db: DB, member: Access
) -> schema.Reference:
    project = _edit(db, member)
    row = _reference(db, project.id, reference_id)
    previous = _resource(row)["hook_family"]
    row.family = family_for(row.fields["title"], data.hook_family)
    row.search_text = _search_text(row.fields, row.family)
    log_event(
        db,
        member,
        "titles.classified",
        row.id,
        previous=previous,
        family=row.family,
        automatic=not data.hook_family,
    )
    return schema.Reference(**_resource(row))


def _resolve_import(
    db: Session, pid: UUID, data: schema.ImportTitles, rows: list[dict]
) -> dict[str, UUID]:
    requested = {r["ref_title_id"] for r in rows if r["ref_title_id"]}
    refs = {}
    query = _resources(pid).where(TitleResource.external_id.in_(requested))
    if data.reference_batch_id:
        query = query.where(TitleResource.batch_id == data.reference_batch_id)
    for ref in db.scalars(query):
        if ref.external_id in refs:
            raise HTTPException(422, "参考编号对应多个批次。请指定历史标题批次。")
        refs[ref.external_id] = ref.id
    if requested - refs.keys():
        raise HTTPException(422, "找不到参考标题。请检查项目、导入批次和原编号。")
    return refs


@router.post("/import")
def import_titles(data: schema.ImportTitles, db: DB, member: Access) -> schema.ImportedTitles:
    require_editor(member)
    try:
        rows = rules.parse_csv(data.kind, data.content)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    project = _edit(db, member)
    delivery = None
    refs = {}
    if data.kind == "candidates":
        if not data.edit_id or not data.output_version_id:
            raise HTTPException(422, "请将原 edit_id 对应到已选定的成片。")
        delivery = _target(db, project, data.output_version_id)
        rows = [r for r in rows if r["edit_id"] == data.edit_id]
        if not rows:
            raise HTTPException(422, "文件中没有该 edit_id。")
        refs = _resolve_import(db, project.id, data, rows)
    elif data.edit_id is not None or data.output_version_id or data.reference_batch_id:
        raise HTTPException(422, "只有候选表可指定成片和参考批次。")

    # Include resolved identities so recycled partner IDs never rebind an old import.
    digest = sha256(
        json.dumps(
            [data.kind, data.output_version_id, refs, rows],
            default=str,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    existing = db.scalar(
        select(TitleBatch.id).where(
            TitleBatch.project_id == project.id, TitleBatch.fingerprint == digest
        )
    )
    if existing:
        return schema.ImportedTitles(batch_id=existing, imported=0, skipped=len(rows))
    batch = TitleBatch(
        project_id=project.id, actor_id=member.user_id, kind=data.kind, fingerprint=digest
    )
    db.add(batch)
    db.flush()
    if delivery:
        for row in rows:
            reference = refs.get(row.pop("ref_title_id"))
            db.add(
                delivery.candidate(
                    project_id=project.id,
                    actor_id=member.user_id,
                    batch_id=batch.id,
                    source="import",
                    reference_id=reference,
                    reason="来自伙伴候选表",
                    **row,
                )
            )
    else:
        key = {"history": "title_id", "patterns": "pattern_id", "tags": "tag"}[data.kind]
        for row in rows:
            family = (
                family_for(row["title"], row["hook_family"]) if data.kind == "history" else None
            )
            db.add(
                TitleResource(
                    project_id=project.id,
                    batch_id=batch.id,
                    kind=data.kind,
                    external_id=row[key],
                    family=family,
                    product_id=row.get("product_id", ""),
                    normalized=rules.normalize(row.get("title", "")),
                    search_text=_search_text(row, family),
                    fields=row,
                )
            )
    log_event(db, member, "titles.imported", batch.id, kind=data.kind, rows=len(rows))
    return schema.ImportedTitles(batch_id=batch.id, imported=len(rows), skipped=0)


@router.post("/match")
def match(data: schema.TitleMatch, db: DB, member: Access) -> schema.MatchedTitles:
    project = _edit(db, member)
    target = _target(db, project, data.output_version_id)
    if _conflict(project, data.product_id):
        raise HTTPException(422, "参考商品与本项目不符。")
    prior = db.execute(
        select(
            TitleCandidate.normalized,
            TitleCandidate.status,
            TitleCandidate.source,
            TitleResource.product_id,
        )
        .outerjoin(TitleResource, TitleCandidate.reference_id == TitleResource.id)
        .where(
            TitleCandidate.project_id == project.id,
            TitleCandidate.output_version_id == data.output_version_id,
        )
    ).all()
    seen = {r.normalized for r in prior}
    remaining = 5 - sum(
        r.source == "match" and r.status in LIVE and r.product_id == data.product_id for r in prior
    )
    rows = db.scalars(
        _resources(project.id)
        .where(TitleResource.product_id == data.product_id, TitleResource.normalized != "")
        .order_by(TitleResource.external_id, TitleResource.id)
    ).all()
    if not rows:
        raise HTTPException(422, "该商品没有可匹配的标题。请检查历史库或手动添加。")
    history = [_resource(r) for r in rows if r.normalized not in seen]
    if data.family:
        history = [r for r in history if r["hook_family"] == data.family]
    options = rank.rank_history(
        history,
        target.view.evidence,
        target.points,
        project.product,
        production.uses(db, project.id),
        limit=remaining,
    )
    added = 0
    # The library shows newest first. Insert the strongest match last within this batch.
    for option in reversed(options):
        row = target.candidate(
            project_id=project.id,
            actor_id=member.user_id,
            source="match",
            reference_id=UUID(option.pop("reference_id")),
            **option,
        )
        db.add(row)
        added += 1
    if added:
        log_event(db, member, "titles.matched", data.output_version_id, added=added)
    return schema.MatchedTitles(added=added)


@router.post("/generate")
def generate_titles(
    data: schema.TitleGenerationRequest, db: DB, member: Access
) -> schema.GeneratedBatch:
    project = _edit(db, member)
    ids = data.output_version_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "同一批次不能重复选择成片。")
    if data.product_id and _conflict(project, data.product_id):
        raise HTTPException(422, "参考商品与本项目不符。")
    # Lock in stable order, then process in the operator's batch order.
    current = {oid: _target(db, project, oid) for oid in sorted(ids)}
    return production.generate(db, project, member, data, [current[oid] for oid in ids])


def _active(db: Session, pid: UUID, cid: UUID) -> TitleCandidate:
    row = db.scalar(
        select(TitleCandidate).where(TitleCandidate.project_id == pid, TitleCandidate.id == cid)
    )
    if not row:
        raise HTTPException(404, "找不到该项目候选。")
    if row.status not in LIVE:
        raise HTTPException(409, "候选已归档或改写。请刷新。")
    return row


def _reference(db: Session, pid: UUID, rid: UUID | None) -> TitleResource | None:
    if not rid:
        return None
    ref = db.scalar(_resources(pid).where(TitleResource.id == rid))
    if not ref:
        raise HTTPException(404, "找不到该项目参考标题。")
    return ref


@router.post("/candidates")
def write_title(data: schema.WriteTitle, db: DB, member: Access) -> schema.CandidateView:
    project = _edit(db, member)
    target = _target(db, project, data.output_version_id)
    if issues := rules.format_issues(data.title, data.hashtags):
        raise HTTPException(422, " ".join(issues))
    ref = _reference(db, project.id, data.reference_id)
    previous = None
    if data.previous_id:
        previous = _active(db, project.id, data.previous_id)
        if previous.output_version_id != data.output_version_id:
            raise HTTPException(409, "不能将文案版本移到其他成片。")
        if data.was_selected != (previous.status == "selected"):
            raise HTTPException(409, "选用状态已变化。请刷新后重新确认改写。")
    draft = None
    if data.rewrite_id:
        draft = db.scalar(
            select(TitleRewrite).where(
                TitleRewrite.id == data.rewrite_id,
                TitleRewrite.project_id == project.id,
                TitleRewrite.candidate_id == data.previous_id,
                TitleRewrite.status == "waiting_review",
            )
        )
        if not previous or not draft or not draft.text:
            raise HTTPException(409, "请刷新待审改写及原稿。")
        if production.rewrite_snapshot(project, previous, target) != (draft.context, draft.digest):
            raise HTTPException(409, "改写依据已变化。请刷新。")
        if rules.normalize(data.title) == rules.normalize(draft.text):
            raise HTTPException(422, "请修改建议文本或返回改写预览进行采纳。")
        draft.status = "edited"
    if previous:
        production.retire(db, previous, "superseded")
    row = target.candidate(
        project_id=project.id,
        actor_id=member.user_id,
        source="manual",
        version=previous.version + 1 if previous else 1,
        reason="AI 建议转人工改写" if draft else "人工改写" if previous else "人工添加",
        evidence=previous.evidence
        if previous and previous.reference_id == data.reference_id
        else "",
        edit_id=previous.edit_id if previous else "",
        hook_family=family_for(data.title, data.hook_family),
        generation=previous.generation if previous else None,
        **data.model_dump(
            exclude={"output_version_id", "was_selected", "hook_family", "rewrite_id"}
        ),
    )
    db.add(row)
    db.flush()
    if draft:
        draft.result_candidate_id = row.id
        draft.confirmed_by, draft.confirmed_at = member.user_id, now()
        log_event(db, member, "title_rewrite.edited", draft.id, result_candidate_id=str(row.id))
    log_event(
        db, member, "titles.saved", row.id, version=row.version, output=str(row.output_version_id)
    )
    return _saved_view(db, row, project, ref)


@router.post("/candidates/{candidate_id}/decision")
def decide(
    candidate_id: UUID,
    data: schema.TitleDecision,
    db: DB,
    member: Access,
) -> schema.CandidateView:
    project = _edit(db, member)
    row = _active(db, project.id, candidate_id)
    _target(db, project, row.output_version_id)
    ref = _reference(db, project.id, row.reference_id)
    current = db.scalar(
        select(TitleCandidate).where(
            TitleCandidate.project_id == project.id,
            TitleCandidate.output_version_id == row.output_version_id,
            TitleCandidate.status == "selected",
        )
    )
    if (current.id if current else None) != data.previous_selected_id:
        raise HTTPException(409, "选用状态已变化。请刷新后重试。")
    if data.action == "select":
        view = _view(row, project, ref)
        if view.blockers:
            raise HTTPException(422, " ".join(view.blockers))
        if ref and ref.product_id != data.confirmed_product_id:
            raise HTTPException(422, "请先核对参考商品编号与成片是否一致。")
        if current == row:
            return _saved_view(db, row, project, ref)
        if current:
            current.status = "active"
            db.flush()
        row.status = "selected"
    elif data.action == "unselect":
        if row != current:
            raise HTTPException(409, "该候选未被选用。")
        row.status = "active"
    else:
        if row == current:
            raise HTTPException(409, "请先撤销选用。")
        production.retire(db, row, "archived")
    log_event(
        db,
        member,
        f"titles.{data.action}",
        row.id,
        output=str(row.output_version_id),
        previous=str(current.id) if current else None,
        product_checked=bool(ref and data.action == "select"),
    )
    return _saved_view(db, row, project, ref)


@router.get(
    "/export",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def export(output_version_id: UUID, db: DB, member: Access) -> Response:
    project = db.get_one(Project, member.project_id)
    if output_version_id not in _deliveries(db, project, output_version_id, history=True):
        raise HTTPException(409, "请选择本项目已审核的交付版本。")
    query = (
        select(TitleCandidate, TitleResource.external_id)
        .outerjoin(TitleResource, TitleResource.id == TitleCandidate.reference_id)
        .where(
            TitleCandidate.project_id == member.project_id,
            TitleCandidate.output_version_id == output_version_id,
            TitleCandidate.status.in_(LIVE),
        )
        .order_by(TitleCandidate.created_at, TitleCandidate.id)
    )
    rows = []
    seen = set()
    current = db.execute(query).all()
    # Partner tools group by edit_id. Keep a single key for the entire output even
    # when imported titles are mixed with manual drafts or multiple legacy batches.
    keys = {row.edit_id for row, _ in current if row.edit_id}
    edit_id = keys.pop() if len(keys) == 1 else str(output_version_id)
    for row, external_id in current:
        title_id = row.title_id or str(row.id)
        if (edit_id, title_id) in seen:
            title_id = str(row.id)
        seen.add((edit_id, title_id))
        rows.append(
            {
                "edit_id": edit_id,
                "title_id": title_id,
                "title": row.title,
                "hook_family": family_for(row.title, row.hook_family),
                "hashtags": row.hashtags,
                "ref_title_id": external_id or "",
                "note": row.note,
            }
        )
    if not rows:
        raise HTTPException(409, "该成片没有可导出的当前候选。")
    return Response(
        rules.export_csv(rows),
        media_type="text/csv",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="titles-{output_version_id}.csv"',
        },
    )
