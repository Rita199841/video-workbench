"""Narrow bindings to the same project-scoped services used by the workbench UI."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import publish_media, publishing, titles
from app.harness import (
    planner,
    renders,
    storyboard,
    title_rewrite,
    track_a,
    track_a_mix,
    video_analysis,
)
from app.harness.model_router import Route
from app.harness.orchestration_inputs import RunInputs, scoped
from app.integrations.storage import StorageAdapter
from app.models import (
    AnalysisRun,
    Asset,
    AssetVersion,
    CostEntry,
    LoginSession,
    Member,
    OrchestratorRun,
    OrchestratorStep,
    PlannerAttempt,
    Project,
    RenderRun,
    StoryboardRun,
    TitleCandidate,
    TitleRewrite,
    TrackAMix,
    now,
)

PAID = {
    "planner": PlannerAttempt,
    "analysis": AnalysisRun,
    "storyboard": StoryboardRun,
    "title_rewrite": TitleRewrite,
}
JOBS = {**PAID, "mix": TrackAMix, "render": RenderRun}


def validate_assets(db: Session, pid: UUID, data: RunInputs):
    # Reject foreign or reference material even before constructing a work order.
    identifiers = set()
    if data.preflight:
        identifiers.update(s.asset_version_id for s in data.preflight.inventory)
    if data.mix:
        identifiers.update(s.asset_version_id for s in data.mix.shots)
        if data.mix.audio_version_id:
            identifiers.add(data.mix.audio_version_id)
    if data.storyboard:
        identifiers.update(data.storyboard.asset_version_ids)
    if identifiers:
        rows = dict(
            db.execute(
                select(AssetVersion.id, Asset.scope)
                .join(Asset)
                .where(Asset.project_id == pid, AssetVersion.id.in_(identifiers))
            ).all()
        )
        if identifiers - set(rows):
            raise HTTPException(404, "素材版本不可访问。")
        if set(rows.values()) - {"licensed_editable", "internal_original"}:
            raise HTTPException(422, "参考片仅供研究。请使用可剪辑素材。")
    if data.title_rewrite:
        scoped(db, TitleCandidate, pid, data.title_rewrite.candidate_id)
    if data.publish_plan_id:
        publishing._plan(db, pid, data.publish_plan_id)


@dataclass
class PlanningContext:
    db: Session
    member: Member


@dataclass
class Services(PlanningContext):
    account: LoginSession
    store: StorageAdapter
    background: BackgroundTasks

    def preflight(self, request_id, data, source):
        return track_a.check(
            UUID(source["research_item_id"]),
            track_a.DecodeRequest(
                request_key=request_id,
                asset_version_id=UUID(source["asset_version_id"]),
                **data.preflight.model_dump(),
            ),
            self.db,
            self.account,
        )

    def start_production(self, step, data, outputs):
        if step.step_key == "mix":
            return track_a_mix.start(
                UUID(outputs["preflight"]),
                track_a_mix.MixRequest(request_key=step.id, **data.mix.model_dump()),
                self.background,
                self.db,
                self.account,
            )
        return renders.start(
            UUID(outputs["storyboard"]),
            renders.RenderStart(request_key=step.id, **data.render.model_dump()),
            self.background,
            self.db,
            self.account,
            self.store,
        )

    def start_paid(
        self, run: OrchestratorRun, step: OrchestratorStep, data: RunInputs, route: Route
    ) -> UUID:
        ctx = run.context_json
        source = ctx["source"]
        key = step.step_key
        if key == "planner":
            return planner.start(
                self.db, self.member, step, route, ctx["planner_payload"], self.background
            )
        if key == "title_rewrite":
            edit = data.title_rewrite
            title = scoped(self.db, TitleCandidate, run.project_id, edit.candidate_id)
            if str(title.output_version_id) != ctx["delivery"]:
                raise HTTPException(409, "标题与已审核交付版本不一致。")
            return title_rewrite.start(
                title.id,
                title_rewrite.RewriteStart(
                    direction=edit.direction,
                    digest=edit.digest,
                    confirmed=True,
                    request_id=step.id,
                    **route.model_dump(),
                ),
                self.background,
                self.db,
                self.member,
            ).id
        quote = dict(
            request_key=step.id,
            approved_provider=route.provider,
            approved_model=route.model,
            approved_reserve_cents=route.reserve_cents,
            allow_external=True,
        )
        if key == "analysis":
            request = video_analysis.Start(
                asset_version_id=UUID(source["asset_version_id"]), **quote
            )
            return video_analysis.start(
                UUID(source["research_item_id"]), request, self.background, self.db, self.account
            ).id
        request = storyboard.StoryStart(**data.storyboard.model_dump(), **quote)
        return storyboard.start(
            UUID(ctx["outputs"]["analysis"]), request, self.background, self.db, self.account
        ).id

    def job(self, step):
        row = scoped(self.db, JOBS[step.step_key], self.member.project_id, UUID(step.output_ref))
        if step.step_key in PAID and row.charge_id:
            charge = scoped(self.db, CostEntry, row.project_id, row.charge_id)
            step.cost_cents = charge.amount_cents
        return row

    def revision(self, step, replacement_id: UUID):
        previous = self.job(step)
        follow = scoped(self.db, JOBS[step.step_key], self.member.project_id, replacement_id)
        if step.step_key == "mix":
            related = follow.parent_mix_id == previous.id and follow.run_id == previous.run_id
        else:
            related = (
                follow.parent_render_id == previous.id
                and follow.root_delivery_task_id == previous.root_delivery_task_id
            )
        if previous.review_decision != "changes_requested" or not related:
            raise HTTPException(409, "需提供业务审核页生成的直接返修版本。")
        step.output_ref = str(follow.id)

    def verify_gate(self, run, step, data):
        key = step.step_key
        ctx = run.context_json
        if key == "trend_validation":
            if ctx["trend_validation"]["recommendation"] == "SKIP":
                raise HTTPException(409, "候选已被判定跳过。请跳过或修订证据。")
        elif key == "preflight":
            track_a.choose(
                UUID(ctx["source"]["research_item_id"]),
                UUID(step.output_ref),
                track_a.Handoff(route="A"),
                self.db,
                self.account,
            )
        elif key == "publish":
            if not data.publish_plan_id:
                raise HTTPException(409, "请先在发布中心确认计划并提供 publish_plan_id。")
            plan = publishing._plan(self.db, run.project_id, data.publish_plan_id)
            if str(plan.output_version_id) != ctx["delivery"]:
                raise HTTPException(409, "发布计划未绑定此次审核的交付版本。")
            publishing._integrity(plan)
            publishing._verify(self.db.get_one(Project, run.project_id), plan, approved=True)
            publish_media.read_video(self.store, plan)
            step.output_ref = str(plan.id)
            ctx["publish_digest"] = plan.digest
        elif key in ("mix", "render"):
            row = self.job(step)
            output = row.output_version_id
            project = self.db.get_one(Project, run.project_id)
            if not output or output not in titles._deliveries(self.db, project, output):
                raise HTTPException(409, "请先在成片审核页通过并选用当前交付版本。")
            ctx["delivery"] = str(output)
        elif key == "planner":
            row = self.job(step)
            if not row.result or row.status != "waiting_review":
                raise HTTPException(409, "规划结果待核实。")
            row.status = "confirmed"
            row.confirmed_by = self.member.user_id
            row.confirmed_at = now()
        elif self.job(step).status != "confirmed":
            raise HTTPException(409, "请先在业务审核页确认并锁定该版本。")
