"""Finite, caller-driven orchestration. Each command owns a short transaction, never a loop."""

import hashlib
import json
from copy import deepcopy
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm.attributes import flag_modified

from app import projects
from app.auth import log_event, require_editor
from app.harness import daily_budget, media_proxy, orchestration_media, paid
from app.harness.context_builder import build_project_context
from app.harness.model_router import (
    OrchestratorPlanner,
    Route,
    RuleBasedPlanner,
    StepSpec,
    resolve_routes,
)
from app.harness.orchestration_inputs import (
    Command,
    Create,
    GateResolution,
    RunInputs,
    Trend,
    evidence_card,
    inspect_inputs,
)
from app.harness.orchestration_services import PAID, PlanningContext, Services, validate_assets
from app.harness.planner import ExternalPlanner
from app.harness.registry import registered_skills
from app.models import AuditEvent, OrchestratorRun, OrchestratorStep, Project, now

TERMINAL = {"completed", "cancelled", "failed"}
DONE = {"completed", "skipped"}


def _claim(svc: PlanningContext, command: Command, action: str, run_id: UUID | None):
    """Claim before side effects. A conflicting insert waits for the winner's commit."""
    db, member = svc.db, svc.member
    require_editor(member)
    body = json.dumps(command.model_dump(mode="json"), sort_keys=True, allow_nan=False)
    if len(body.encode()) > 512 * 1024 or "\\u0000" in body:
        raise HTTPException(422, "输入过大或包含空字符。")
    digest = hashlib.sha256(body.encode()).hexdigest()
    rid = run_id or uuid4()
    details = {"run_id": str(rid), "operation": action, "digest": digest}
    key = dict(
        target_id=member.project_id, action="orchestrator.request", request_key=command.request_id
    )
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(AuditEvent)
        .values(**key, actor_id=member.user_id, project_id=member.project_id, details=details)
        .on_conflict_do_nothing(index_elements=["target_id", "action", "request_key"])
        .returning(AuditEvent.id)
    )
    if db.scalar(stmt):
        return rid, False
    entry = db.scalars(select(AuditEvent).filter_by(**key)).one()
    if (
        entry.actor_id != member.user_id
        or entry.details["digest"] != digest
        or entry.details["operation"] != action
        or (run_id and str(run_id) != entry.details["run_id"])
    ):
        raise HTTPException(409, "request_id 已用于不同操作、操作者或输入。")
    return UUID(entry.details["run_id"]), True


def _plan(svc: PlanningContext, request: Create, rid: UUID):
    db, member = svc.db, svc.member
    context = build_project_context(db, member.project_id)
    catalog = registered_skills()
    initial = context.model_dump(mode="json")
    pack = initial.pop("pack_config")
    data = request.inputs.model_copy(
        update={
            "research_item_id": request.research_item_id,
            "asset_version_id": request.asset_version_id,
        }
    )
    validate_assets(db, member.project_id, data)
    check = inspect_inputs(db, member.project_id, data, request.track)
    routes = resolve_routes(pack)
    planner: OrchestratorPlanner = (
        ExternalPlanner() if routes["orchestrator"].reserve_cents else RuleBasedPlanner()
    )
    plan = planner.plan(
        request.track,
        context,
        catalog,
        has_research=bool(check["research_item_id"]),
        has_asset=bool(check["asset_version_id"]),
        rewrite=request.rewrite_title,
    )
    title = resolve_routes(pack, for_title=True)["creative_copy"] if request.rewrite_title else None
    ctx = {
        "initial": initial,
        "input_check": check,
        "source": deepcopy(check),
        "inputs": data.model_dump(mode="json", exclude_none=True),
        "track": plan.track,
        "plan": plan.model_dump(mode="json")["steps"],
        "models": {k: v.model_dump() for k, v in routes.items()},
        "title_model": title.model_dump() if title else None,
        "outputs": {},
        "history": [],
        "waiting": None,
    }
    if routes["orchestrator"].reserve_cents:
        ctx["planner_payload"] = {
            "track": plan.track,
            "goal": request.goal,
            "editable_assets": context.editable_assets,
            "steps": [s.key for s in plan.steps],
        }
    run = OrchestratorRun(
        id=rid,
        project_id=member.project_id,
        created_by=member.user_id,
        goal=request.goal,
        status="planned",
        pack_snapshot=pack,
        context_json=ctx,
        request_key=request.request_id,
    )
    db.add(run)
    db.flush()
    for spec in plan.steps:
        db.add(
            OrchestratorStep(
                run_id=rid,
                step_key=spec.key,
                status="pending",
                executor_type=spec.kind,
                executor_name=spec.executor,
                input_ref="context:inputs",
            )
        )
    log_event(
        db, member, "orchestrator.created", rid, request_key=request.request_id, track=plan.track
    )
    db.flush()
    return run


def apply(svc: Services, op: str, command: Command, run_id: UUID | None = None) -> UUID:
    if command.request_id.startswith("daily:"):
        raise HTTPException(422, "该请求前缀由每日备料保留。")
    rid, replay = _claim(svc, command, op, run_id)
    db, member = svc.db, svc.member
    if replay:
        return rid
    if isinstance(command, Create):
        run = _plan(svc, command, rid)
        if not command.auto_advance:
            return rid
    else:
        run = db.scalar(
            select(OrchestratorRun)
            .filter_by(project_id=member.project_id, id=rid)
            .with_for_update()
        )
        if not run:
            raise HTTPException(404, "找不到此项目的编排记录。")
        if not run.request_key or run.status in TERMINAL:
            raise HTTPException(409, "旧版快照或已终结任务不可推进。")
    runtime = Runtime(svc, run, command.request_id)
    if op == "cancel":
        runtime.cancel()
    elif isinstance(command, GateResolution):
        runtime.resolve(command)
    else:
        runtime.advance()
    flag_modified(run, "context_json")
    db.flush()
    return rid


class Runtime:
    def __init__(self, svc: Services | PlanningContext, run: OrchestratorRun, request_id: str):
        self.svc, self.db, self.member = svc, svc.db, svc.member
        self.run, self.ctx, self.request_id = run, run.context_json, request_id
        self.steps = {
            s.step_key: s
            for s in self.db.scalars(select(OrchestratorStep).filter_by(run_id=run.id))
        }
        self.spec = next(
            (
                StepSpec.model_validate(spec)
                for spec in self.ctx["plan"]
                if self.steps[spec["key"]].status not in DONE
            ),
            None,
        )
        if not self.spec:
            raise HTTPException(409, "没有可推进的步骤。")
        self.step = self.steps[self.spec.key]
        self.key = self.step.step_key
        self.data = RunInputs.model_validate(self.ctx["inputs"])

    def event(self, action, **fields):
        log_event(
            self.db,
            self.member,
            "orchestrator." + action,
            self.run.id,
            request_key=self.request_id,
            step=self.key,
            step_id=str(self.step.id),
            **fields,
        )

    def wait(self, gate, reason, **extra):
        self.run.status = self.step.status = "waiting_gate"
        self.run.current_gate = gate
        self.ctx["quality"] = "HOLD"
        self.ctx["waiting"] = {
            "gate": gate,
            "reason": reason,
            "step_id": str(self.step.id),
            "step": self.key,
            **extra,
        }
        self.event("gate_waiting", gate=gate, reason=reason)

    def done(self):
        self.step.status = "completed"
        self.ctx["quality"] = "PASS"
        if self.key not in PAID:
            self.step.cost_cents = 0
        if self.step.output_ref:
            self.ctx["outputs"][self.key] = self.step.output_ref
        self.run.status = (
            "completed" if all(s.status in DONE for s in self.steps.values()) else "running"
        )

    def failure(self, reason):
        self.step.status = self.run.status = "failed"
        self.ctx["quality"] = "REJECT"
        self.step.error_message = reason

    def cancel(self):
        # Already submitted work belongs to its service and retains its original receipt.
        active = []
        for step in self.steps.values():
            if step.status not in DONE:
                if step.output_ref and step.step_key in PAID:
                    stopped = paid.cancel_queued(
                        self.db, self.member, step.step_key, UUID(step.output_ref), step.id
                    )
                    if stopped:
                        step.cost_cents = 0
                    else:
                        self.svc.job(step)
                        active.append(step.output_ref)
                elif step.output_ref and step.status in ("queued", "running"):
                    active.append(step.output_ref)
                step.status = "skipped"
        self.run.status = "cancelled"
        self.run.current_gate = self.ctx["waiting"] = None
        self.ctx["quality"] = "REJECT"
        self.ctx["submitted_before_cancel"] = active
        self.event("cancelled", submitted=active)

    def source(self):
        current = inspect_inputs(self.db, self.run.project_id, self.data, self.ctx["track"])
        previous = self.ctx["source"]
        for key in ("asset_version_id", "asset_sha256", "research_item_id", "source_type"):
            if previous[key] and previous[key] != current[key]:
                raise HTTPException(409, "来源或版本已变化。请重新规划。")
        self.ctx["source"] = current
        return current

    def route(self):
        title = self.key == "title_rewrite"
        saved = self.ctx["title_model"] if title else self.ctx["models"][self.spec.slot]
        project = self.db.get_one(Project, self.run.project_id)
        if production_pack(project.pack_config) != production_pack(self.run.pack_snapshot):
            raise HTTPException(409, "项目配置已变化。请重新规划并授权。")
        route = resolve_routes(self.run.pack_snapshot, for_title=title)[self.spec.slot]
        if route != Route.model_validate(saved):
            raise HTTPException(409, "模型或报价已变化。请重新规划。")
        return route

    def check_binding(self):
        if self.spec.kind == "skill":
            skill = registered_skills().get(self.spec.executor)
            if not skill or (skill.version, skill.requires_gate, skill.model_slot) != (
                self.spec.version,
                self.spec.gate,
                self.spec.slot,
            ):
                raise HTTPException(409, "Skill 版本或门禁已变化。请重新规划。")

    def queue(self, ident):
        self.step.output_ref = str(ident)
        self.step.status = "queued"
        self.run.status = "running"

    def proxy(self, source):
        vid = UUID(source["asset_version_id"])
        result, ticket = media_proxy.prepare(self.db, self.member, self.svc.store, vid)
        self.step.input_ref = str(vid)
        if result.status == "ready":
            self.step.output_ref = f"proxy_720:{vid}"
            self.done()
        else:
            if ticket:
                self.svc.background.add_task(
                    orchestration_media.send_proxy, self.run.project_id, vid, ticket
                )
            self.queue(f"proxy_720:{vid}")
            if result.status == "processing":
                self.step.status = "running"

    def poll(self):
        if self.key == "proxy_720":
            last = media_proxy._latest(self.db, self.run.project_id, UUID(self.step.input_ref))
            if last and last.action == media_proxy.FAILED:
                return self.failure("代理生成失败。请检查原片和队列后重新规划。")
            self.proxy(self.source())
            return
        if self.key == "scene_detect":
            if now() - paid._utc(self.step.updated_at) > timedelta(minutes=20):
                self.failure("切镜任务超时。请检查混剪队列。")
            return
        row = self.svc.job(self.step)
        self.ctx["job_status"] = row.status
        if row.status in ("queued", "running"):
            self.step.status = row.status
        elif row.status == "needs_reconciliation":
            self.wait("BUDGET", "请先在费用台账核实该笔回执。", charge_id=str(row.charge_id))
        elif row.status in ("waiting_review", "confirmed"):
            if self.key == "planner":
                self.ctx["advice"] = row.result
            self.wait(
                self.spec.gate,
                "请人工核对规划建议。"
                if self.key == "planner"
                else "请在业务页审核并锁定产物。再确认此步骤。",
            )
        else:
            self.failure("下游任务未成功。请查阅原任务记录。")

    def advance(self):
        if self.run.status == "waiting_gate":
            raise HTTPException(409, "需先处理当前门禁。")
        self.run.status = "running"
        self.check_binding()
        if self.step.status in ("queued", "running"):
            self.poll()
        else:
            self.dispatch()
        self.event("step_executed", status=self.step.status, output_ref=self.step.output_ref)

    def dispatch(self):
        source = self.source()
        if source["CONTRADICTORY"]:
            return self.wait("INPUT", "输入证据冲突。", missing=source["CONTRADICTORY"])
        if self.key == "trend_validation":
            if not source["research_item_id"]:
                return self.wait("INPUT", "请选择研究条目。", missing=["research_item_id"])
            card = evidence_card(source, self.data.trend or Trend())
            self.ctx["trend_validation"] = card
            self.step.output_ref = "context:trend_validation"
            self.step.cost_cents = 0
            return self.wait(
                "G1", "确认趋势证据后继续、修订或跳过。", recommendation=card["recommendation"]
            )
        if self.key == "publish":
            return self.wait("G3", "仅接受发布中心已确认、绑定本次交付版本的计划。")
        missing = source["MISSING"]["blocking"].copy()
        if self.key == "preflight" and not source["research_item_id"]:
            missing.append("research_item_id")
        if self.key in (
            "preflight",
            "mix",
            "storyboard",
            "render",
            "title_rewrite",
        ) and not getattr(self.data, self.key):
            missing.append(self.key)
        if missing:
            return self.wait("INPUT", "请补齐所列输入。", missing=missing)
        validate_assets(self.db, self.run.project_id, self.data)
        if self.key in PAID:
            route = self.route()
            budget = projects.read_summary(self.db, self.member)
            reason = "请核对外发范围和单次预留。"
            if not route.reserve_cents:
                reason = "未配置对应付费模型。请配置后重新规划。"
            elif budget.available_cents < route.reserve_cents:
                reason = "可用预算不足。"
            return self.wait(
                "BUDGET", reason, quote=route.model_dump(), available_cents=budget.available_cents
            )
        if self.key == "proxy_720":
            return self.proxy(source)
        if self.key == "scene_detect":
            self.step.input_ref = source["asset_version_id"]
            self.ctx["scene_actor"] = str(self.member.user_id)
            self.queue(self.step.id)
            self.svc.background.add_task(
                orchestration_media.send_scene, self.run.id, self.step.id, self.member.user_id
            )
        elif self.key == "preflight":
            prior = self.ctx.get("prior_preflight")
            if prior and str(self.data.preflight.previous_run_id) != prior:
                return self.wait("INPUT", "修订预检须指向上一版。", missing=["preflight"])
            row = self.svc.preflight(uuid4() if prior else self.step.id, self.data, source)
            self.step.output_ref = str(row.id)
            self.step.cost_cents = 0
            self.ctx["preflight_code"] = row.code
            self.wait("G1", "请审核归因和库存。缺料时须修订并重新预检。")
        elif self.key in ("mix", "render"):
            self.queue(self.svc.start_production(self.step, self.data, self.ctx["outputs"]).id)
        else:
            raise HTTPException(409, "没有注册此执行器。")

    def authorize(self, command):
        if self.step.output_ref:
            if command.authorization or self.svc.job(self.step).status == "needs_reconciliation":
                raise HTTPException(409, "请在费用台账完成原费用核实。不可重复授权。")
            self.poll()
            return
        route = self.route()
        auth = command.authorization
        if (
            not auth
            or not auth.allow_external
            or auth.step_id != self.step.id
            or not route.reserve_cents
            or auth.reserve_cents != route.reserve_cents
        ):
            raise HTTPException(409, "须明确授权此步骤外发并确认当前预留金额。")
        source = self.source()
        if source["MISSING"]["blocking"] or source["CONTRADICTORY"]:
            raise HTTPException(409, "请先核对来源。")
        validate_assets(self.db, self.run.project_id, self.data)
        if "daily_batch_id" in self.ctx:
            daily_budget.guard(self.db, self.member, self.run, route.reserve_cents, step=self.step)
        self.queue(self.svc.start_paid(self.run, self.step, self.data, route))
        self.event("step_executed", status="queued", output_ref=self.step.output_ref)

    def supplement(self, command):
        extra = command.inputs.model_dump(mode="json", exclude_none=True)
        if not extra:
            return
        if command.gate == "BUDGET":
            raise HTTPException(409, "不得在费用确认时更改输入。请先修订。")
        allowed = {self.key}
        if self.key == "trend_validation":
            allowed = {"trend"}
        if command.gate == "INPUT":
            allowed.update(["asset_version_id", "research_item_id", "trend"])
        elif self.key == "publish":
            allowed = {"publish_plan_id"}
        elif command.decision != "revise":
            allowed = set()
        if set(extra) - allowed:
            raise HTTPException(409, "请仅补充当前步骤所需信息。")
        if self.key in {*PAID, "mix", "render"} and self.step.output_ref:
            raise HTTPException(409, "已派发的输入不可覆盖。")
        merged = {**self.ctx["inputs"], **extra}
        if (
            self.key == "preflight"
            and "research_item_id" in extra
            and self.ctx["source"]["asset_scope"] != "reference_only"
        ):
            # Keep the preprocessed editable upload separate from the reference.
            merged.pop("asset_version_id", None)
        self.data = RunInputs.model_validate(merged)
        validate_assets(self.db, self.run.project_id, self.data)
        current = inspect_inputs(self.db, self.run.project_id, self.data, self.ctx["track"])
        before = self.ctx["source"]
        if current["CONTRADICTORY"]:
            raise HTTPException(409, "补充的来源与素材仍不一致。")
        if (
            self.steps.get("trend_validation")
            and self.steps["trend_validation"].status == "completed"
        ):
            if current["research_item_id"] != before["research_item_id"] or "trend" in extra:
                raise HTTPException(409, "已确认的趋势来源不可替换。")
        if (
            before["asset_version_id"]
            and not before["CONTRADICTORY"]
            and (
                before["asset_version_id"] != current["asset_version_id"]
                and not (self.key == "preflight" and before["asset_scope"] != "reference_only")
            )
        ):
            raise HTTPException(409, "不可替换已处理的素材版本。")
        self.ctx["source"] = current
        self.ctx["inputs"] = merged

    def revise(self):
        if self.key == "preflight" and self.step.output_ref:
            # A new preflight must reference the previous version and use a new service key.
            self.ctx["prior_preflight"] = self.step.output_ref
            self.step.output_ref = None
        if self.key == "trend_validation":
            self.ctx.pop("trend_validation", None)
            self.step.output_ref = None
        # If already paid/submitted, return to observing that job, never resend it.
        self.step.status = "running" if self.step.output_ref else "pending"

    def resolve(self, command: GateResolution):
        if (
            self.run.status != "waiting_gate"
            or self.step.status != "waiting_gate"
            or command.gate != self.run.current_gate
            or (command.step_id and command.step_id != self.step.id)
        ):
            raise HTTPException(409, "当前门禁或步骤不一致。")
        if command.replacement_job_id and (command.gate != "G2" or command.decision != "revise"):
            raise HTTPException(409, "仅 G2 返修可以关联新成片。")
        if command.authorization and (command.gate != "BUDGET" or command.decision != "approve"):
            raise HTTPException(409, "仅费用门禁可接受授权。")
        if command.skip and (
            self.key != "trend_validation" or command.gate != "G1" or command.decision != "approve"
        ):
            raise HTTPException(409, "仅预评估确认时可以跳过候选。")
        if command.gate == "INPUT" and command.decision == "approve":
            pending = self.ctx["waiting"].get("missing", [])
            if not command.inputs.model_fields_set:
                current = self.source()
                if (
                    current["CONTRADICTORY"]
                    or current["MISSING"]["blocking"]
                    or any(k not in ("asset_version_id", "research_item_id") for k in pending)
                ):
                    raise HTTPException(409, "输入仍不完整。请先补充证据。")
        self.ctx["history"].append(
            {
                "waiting": self.ctx["waiting"],
                "decision": command.decision,
                "actor": str(self.member.user_id),
                "note": command.note,
                "skip": command.skip,
                "inputs": command.inputs.model_dump(mode="json", exclude_none=True),
                "output": self.step.output_ref,
                "evidence": self.ctx.get("trend_validation")
                if self.key == "trend_validation"
                else None,
            }
        )
        self.run.current_gate = self.ctx["waiting"] = None
        self.run.status = "running"
        if command.decision == "reject":
            self.cancel()
        elif command.skip:
            for step in self.steps.values():
                if step.status not in DONE:
                    step.status = "skipped"
            self.run.status = "completed"
            self.ctx["outcome"] = "skipped"
            self.ctx["quality"] = "REJECT"
        else:
            self.check_binding()
            self.supplement(command)
            if command.replacement_job_id:
                self.svc.revision(self.step, command.replacement_job_id)
            if command.decision == "revise" or command.gate == "INPUT":
                self.revise()
            elif command.gate == "BUDGET":
                self.authorize(command)
            else:
                self.source()
                self.svc.verify_gate(self.run, self.step, self.data)
                self.done()
        self.event(
            "gate_resolved",
            gate=command.gate,
            decision=command.decision,
            note=command.note,
            skip=command.skip,
            authorization=command.authorization.model_dump(mode="json")
            if command.authorization
            else None,
        )


def production_pack(pack):
    # Scheduling preferences are not creative input or model authorization.
    value = dict(pack)
    ext = dict(value.pop("extensions", {}))
    ext.pop("daily_automation", None)
    if ext:
        value["extensions"] = ext
    return value


def daily_trend(svc: PlanningContext, request: Create, batch_id: UUID):
    """A worker has no login session, publishing service, or paid dispatch capabilities."""
    rid, replay = _claim(svc, request, "create", None)
    if replay:
        return svc.db.get_one(OrchestratorRun, rid)
    run = _plan(svc, request, rid)
    run.context_json["daily_batch_id"] = str(batch_id)
    runtime = Runtime(svc, run, request.request_id)
    if runtime.key != "trend_validation":
        raise HTTPException(409, "每日备料只能执行免费趋势评估。")
    runtime.advance()
    if run.status != "waiting_gate" or run.current_gate not in {"G1", "INPUT"}:
        raise HTTPException(409, "每日备料必须停在人工门禁。")
    flag_modified(run, "context_json")
    svc.db.flush()
    return run
