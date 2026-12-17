"""Project-scoped snapshots only. The caller must first authorize project membership."""

from collections import Counter
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, JsonValue, PlainSerializer
from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app import publishing
from app.models import (
    AnalysisRun,
    Asset,
    Project,
    PublishAttempt,
    PublishBatch,
    PublishPlan,
    RenderRun,
    ResearchItem,
    StoryboardRun,
    TrackAMix,
    TrackARun,
)


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


def _export(value):
    if isinstance(value, Mapping):
        return {k: _export(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_export(v) for v in value]
    return value


# Frozen models alone do not protect nested configuration or the underlying ORM JSON.
Snapshot = Annotated[Mapping[str, JsonValue], AfterValidator(_freeze), PlainSerializer(_export)]


class ProjectContext(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    project_id: UUID
    name: str
    product: str
    claims: tuple[str, ...]
    banned_words: tuple[str, ...]
    pack_config: Snapshot
    assets_by_scope: Snapshot
    editable_assets: int
    track_a: Snapshot
    track_b: Snapshot
    publishing: Snapshot


def _preflights(db: Session, project_id: UUID) -> dict[str, int]:
    # The latest decision for each current reference, not one vote per preflight version.
    latest = (
        select(
            TrackARun.item_id,
            ResearchItem.asset_version_id,
            func.max(TrackARun.version).label("version"),
        )
        .join(ResearchItem, ResearchItem.id == TrackARun.item_id)
        .where(ResearchItem.project_id == project_id)
        .group_by(TrackARun.item_id, ResearchItem.asset_version_id)
        .subquery()
    )
    state = case(
        (TrackARun.route.is_not(None), TrackARun.route),
        (TrackARun.code == 3, "needs_material"),
        else_="awaiting_route",
    )
    rows = (
        select(state, func.count())
        .join(
            latest,
            and_(latest.c.item_id == TrackARun.item_id, latest.c.version == TrackARun.version),
        )
        .where(latest.c.asset_version_id == TrackARun.asset_version_id)
        .group_by(state)
    )
    return dict(db.execute(rows).all())


def _publishing(db: Session, project: Project) -> dict:
    # Reuse G3's stale/superseded rules without exposing accounts, captions or storage keys.
    plans = db.scalars(
        select(PublishPlan)
        .where(PublishPlan.project_id == project.id)
        .execution_options(yield_per=100)
    )
    statuses = Counter(publishing._view(project, plan).status for plan in plans)
    attempts = (
        select(PublishAttempt.status, func.count())
        .select_from(PublishAttempt)
        .join(PublishBatch, PublishBatch.id == PublishAttempt.batch_id)
        .join(PublishPlan, PublishPlan.id == PublishAttempt.plan_id)
        .where(PublishPlan.project_id == project.id, PublishBatch.project_id == project.id)
        .group_by(PublishAttempt.status)
    )
    return {"plans": dict(statuses), "attempts": dict(db.execute(attempts).all())}


def build_project_context(db: Session, project_id: UUID) -> ProjectContext:
    """Read one authorized project in caller's transaction. Never flush or dispatch."""
    with db.no_autoflush:
        project = db.get_one(Project, project_id)

        def counts(model, field):
            rows = select(field, func.count()).where(model.project_id == project_id).group_by(field)
            return dict(db.execute(rows).all())

        scopes = {"reference_only": 0, "internal_original": 0, "licensed_editable": 0}
        scopes.update(counts(Asset, Asset.scope))
        selected_a = db.scalar(
            select(func.count())
            .select_from(TrackAMix)
            .where(TrackAMix.project_id == project_id, TrackAMix.selected.is_(True))
        )
        selected_b = db.scalar(
            select(func.count())
            .select_from(RenderRun)
            .where(
                RenderRun.project_id == project_id,
                RenderRun.root_delivery_task_id == RenderRun.id,
                RenderRun.selected_output_version_id.is_not(None),
            )
        )
        return ProjectContext(
            project_id=project.id,
            name=project.name,
            product=project.product,
            claims=tuple(project.claims),
            banned_words=tuple(project.banned_words),
            pack_config=project.pack_config,
            assets_by_scope=scopes,
            editable_assets=scopes["internal_original"] + scopes["licensed_editable"],
            track_a={
                "preflights": _preflights(db, project_id),
                "mixes": counts(
                    TrackAMix, func.coalesce(TrackAMix.review_decision, TrackAMix.status)
                ),
                "selected": selected_a,
            },
            track_b={
                "analysis": counts(AnalysisRun, AnalysisRun.status),
                "storyboards": counts(StoryboardRun, StoryboardRun.status),
                "renders": counts(
                    RenderRun, func.coalesce(RenderRun.review_decision, RenderRun.status)
                ),
                "selected": selected_b,
            },
            publishing=_publishing(db, project),
        )
