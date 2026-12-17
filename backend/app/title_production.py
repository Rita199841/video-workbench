"""Candidate production against the existing project library. No publishing or provider I/O."""

import json
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import title_schema as schema
from app.auth import log_event
from app.integrations import title_generation as gen
from app.integrations import title_ranking as rank
from app.integrations import titles as rules
from app.models import (
    AuditEvent,
    Member,
    Project,
    TitleBatch,
    TitleCandidate,
    TitleResource,
    TitleRewrite,
)

REWRITE_VERSION = "title-rewrite@1"
ENGINE = "local-rules/v1"
LIVE = ("active", "selected")


@dataclass
class Delivery:
    view: schema.TitleOutput
    source_version: str
    points: list[dict]
    mix_id: UUID | None = None
    render_id: UUID | None = None

    def candidate(self, **fields) -> TitleCandidate:
        return TitleCandidate(
            mix_id=self.mix_id,
            render_id=self.render_id,
            output_version_id=self.view.output_version_id,
            normalized=rules.normalize(fields["title"]),
            **fields,
        )


def rewrite_snapshot(project: Project, row: TitleCandidate, target: Delivery) -> tuple[dict, str]:
    # Only text visible in the consent preview. Exclude history metrics and internal IDs.
    points = list(target.points)
    if row.generation:
        origin = row.generation["point"]
        points.sort(key=lambda p: (p["slot"], p["text"]) != (origin["slot"], origin["text"]))
    snippets = list(
        dict.fromkeys(
            f"{point['slot']} · {point['quote']}"
            for point in points
            if len(point["quote"]) <= 240
            and not rules.fact_issues(point["quote"], project.banned_words)
        )
    )[:5]
    context = dict(
        title=row.title,
        tags=row.hashtags,
        product=project.product,
        evidence=snippets,
        forbidden=project.banned_words,
    )
    binding = [
        REWRITE_VERSION,
        str(project.id),
        str(row.id),
        row.status,
        target.source_version,
        context,
    ]
    digest = sha256(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return context, digest


def retire(db: Session, row: TitleCandidate, status: str) -> None:
    row.status = status
    for draft in db.scalars(
        select(TitleRewrite).where(
            TitleRewrite.project_id == row.project_id,
            TitleRewrite.candidate_id == row.id,
            TitleRewrite.status == "waiting_review",
        )
    ):
        draft.status = "superseded"


def family_for(title: str, supplied: str) -> str:
    family = supplied.removesuffix("型")
    return family if family in gen.FAMILIES else gen.classify(title)


def resource(row: TitleResource) -> dict:
    values = {"id": str(row.id), "batch_id": str(row.batch_id), **row.fields}
    if row.kind == "history":
        values["original_family"] = row.fields["hook_family"]
        values["hook_family"] = row.family or family_for(
            row.fields["title"], row.fields["hook_family"]
        )
    return values


def uses(db: Session, project_id: UUID) -> dict[str, int]:
    # Selection events survive a later withdrawal or rewrite. Never infer publication.
    titles = db.scalars(
        select(TitleCandidate.normalized)
        .join(AuditEvent, AuditEvent.target_id == TitleCandidate.id)
        .where(
            TitleCandidate.project_id == project_id,
            AuditEvent.project_id == project_id,
            AuditEvent.action == "titles.select",
        )
    )
    return dict(Counter(titles))


def _notes(
    remaining: int, pool: list[dict], target: Delivery, family: str | None, added: int
) -> str:
    if remaining <= 0:
        return "当前成片已有五条生成候选。可改写或重新生成。"
    if not target.points:
        return "没有提取到有片段依据的卖点。请核对口播、画面描述或分镜。"
    if not pool:
        return (
            f"没有适用的{family}句式。" if family else "没有可安全使用的句式或标签。"
        ) + "请核对片段依据和商品事实。"
    if added < remaining:
        return "排除相同文案、相似表达与重复卖点后缺少新角度。保留已有文案。"
    return "已根据片段和项目商品生成。请逐条核实后预选。"


@dataclass
class Catalog:
    originals: set[str]
    history: list[dict]
    patterns: list[dict]
    tags: list[dict]
    usage: dict[str, int]

    @classmethod
    def load(cls, db: Session, project: Project, product_id: str | None):
        reference_product = project.product if product_id is None else product_id
        originals, history, patterns, tags = set(), [], [], []
        rows = db.scalars(
            select(TitleResource)
            .where(TitleResource.project_id == project.id)
            .order_by(TitleResource.external_id, TitleResource.id)
        )
        for row in rows:
            if row.kind == "history":
                originals.add(row.normalized)
                if (
                    row.normalized
                    and row.product_id == reference_product
                    and not gen.product_issues(
                        project.product,
                        row.fields["title"],
                        row.fields["hashtags"],
                        project.conflicting_terms,
                    )
                ):
                    history.append(resource(row))
            elif row.kind == "patterns":
                patterns.append(resource(row))
            elif row.kind == "tags":
                tags.append(resource(row))
        return cls(originals, history, patterns, tags, uses(db, project.id))


def _generate_one(
    db: Session,
    project: Project,
    member: Member,
    batch: TitleBatch,
    target: Delivery,
    request: schema.TitleGenerationRequest,
    catalog: Catalog,
    seen: set[str],
    previous: list[TitleCandidate],
    index: int,
) -> schema.GeneratedCount:
    output = target.view.output_version_id
    active = [r for r in previous if r.source == "generated" and r.status in LIVE]
    replace = [r for r in active if r.status == "active"] if request.mode == "regenerate" else []
    remaining = 5 - len(active) + len(replace)
    rotation = index + sum(r.source == "generated" for r in previous)
    occupied = {
        rules.normalize(r.generation["point"]["text"])
        for r in active
        if r not in replace and r.generation
    }
    pool, chosen = [], []
    exhausted = bool(target.points) and all(
        rules.normalize(p["text"]) in occupied for p in target.points
    )
    if remaining > 0 and target.points and not exhausted:
        pool = [
            idea
            for idea in gen.generate_pool(
                project.product,
                target.points,
                catalog.patterns,
                catalog.tags,
                project.banned_words,
                rotation,
                project.conflicting_terms,
            )
            if (not request.family or idea["hook_family"] == request.family)
            and rules.normalize(idea["point"]["text"]) not in occupied
            and not rules.blockers(idea["title"], idea["hashtags"], project.banned_words)
            and not gen.product_issues(
                project.product, idea["title"], idea["hashtags"], project.conflicting_terms
            )
        ]
        refs = rank.rank_history(
            catalog.history,
            target.view.evidence,
            target.points,
            project.product,
            catalog.usage,
            limit=50,
        )
        chosen = rank.choose(
            pool,
            refs,
            catalog.originals,
            seen | {r.normalized for r in previous},
            catalog.usage,
            limit=remaining,
            rotation=rotation,
        )
    # With only a partial replacement, retire the old wording for those same
    # angles first. Otherwise a surviving candidate could repeat a new point.
    angles = {rules.normalize(option["point"]["text"]) for option in chosen}
    replace.sort(key=lambda old: rules.normalize(old.generation["point"]["text"]) not in angles)
    archived = replace[: len(chosen)]
    for row in archived:
        retire(db, row, "archived")
    # Keep the newest-first library order consistent with the recommendation order.
    for n, option in reversed(list(enumerate(chosen, 1))):
        point = option["point"]
        trace = schema.GenerationTrace(
            engine=ENGINE,
            source_version=target.source_version,
            batch_id=batch.id,
            point=point,
            rank=n,
            template_id=option["template_id"],
            template=option["template"],
            template_version=option["template_version"],
        )
        ref_id = option.get("reference_id")
        candidate = target.candidate(
            project_id=project.id,
            actor_id=member.user_id,
            batch_id=batch.id,
            title=option["title"],
            hook_family=option["hook_family"],
            hashtags=option["hashtags"],
            source="generated",
            reference_id=UUID(ref_id) if ref_id else None,
            reason=option["reason"],
            evidence=f"{point['source']} · {point['quote']}",
            generation=trace.model_dump(mode="json"),
        )
        seen.add(candidate.normalized)
        db.add(candidate)
    return schema.GeneratedCount(
        output_version_id=output,
        added=len(chosen),
        archived=len(archived),
        reason=(
            "所有可用卖点已有候选。请补充新的片段依据。"
            if exhausted and remaining > 0
            else _notes(remaining, pool, target, request.family, len(chosen))
        ),
    )


def generate(
    db: Session,
    project: Project,
    member: Member,
    request: schema.TitleGenerationRequest,
    targets: list[Delivery],
) -> schema.GeneratedBatch:
    """Run inside the project write lock and the G2 selection locks, as one transaction."""
    fingerprint = f"generate:{request.request_key}"
    payload = request.model_dump(mode="json")
    saved = db.scalar(
        select(TitleBatch).where(
            TitleBatch.project_id == project.id, TitleBatch.fingerprint == fingerprint
        )
    )
    if saved:
        if saved.actor_id != member.user_id or saved.generation["request"] != payload:
            raise HTTPException(409, "本次请求编号已用于其他生成操作。请刷新后重试。")
        return schema.GeneratedBatch(
            batch_id=saved.id, results=saved.generation["results"], replayed=True
        )
    batch = TitleBatch(
        project_id=project.id, actor_id=member.user_id, kind="generate", fingerprint=fingerprint
    )
    db.add(batch)
    db.flush()
    catalog = Catalog.load(db, project, request.product_id)
    seen = set(
        db.scalars(
            select(TitleCandidate.normalized).where(
                TitleCandidate.project_id == project.id,
                (TitleCandidate.source == "generated") | (TitleCandidate.status.in_(LIVE)),
            )
        )
    )
    prior = list(
        db.scalars(
            select(TitleCandidate)
            .where(
                TitleCandidate.project_id == project.id,
                TitleCandidate.output_version_id.in_(request.output_version_ids),
            )
            .order_by(TitleCandidate.created_at, TitleCandidate.id)
        )
    )
    results = []
    for index, target in enumerate(targets):
        previous = [r for r in prior if r.output_version_id == target.view.output_version_id]
        results.append(
            _generate_one(
                db, project, member, batch, target, request, catalog, seen, previous, index
            )
        )
    receipt = schema.GeneratedBatch(batch_id=batch.id, results=results)
    batch.generation = {
        "request": payload,
        "engine": ENGINE,
        "results": receipt.model_dump(mode="json")["results"],
    }
    log_event(
        db,
        member,
        "titles.generated",
        batch.id,
        request_key=str(request.request_key),
        count=sum(r.added for r in results),
        outputs=len(targets),
        mode=request.mode,
    )
    return receipt
