"""Orchestrator integration with real business gates and offline providers."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import func, select
from test_publishing import approved, select_title
from test_renders import ARTIFACTS
from test_renders import draft as draft
from test_research import upload as upload
from test_storyboard import lock_analysis, reconcile
from test_storyboard import setup_story as setup_story
from test_storyboard import story as story
from test_title_rewrite import ACCEPT
from test_title_rewrite import gateway as gateway
from test_titles import event
from test_track_a_flow import stock
from test_track_a_flow import track as track
from test_track_a_review import approval, selection, url
from test_video_analysis import analysis as analysis

from app import assets
from app.core.config import PlannerModel, get_settings
from app.harness import media_proxy, orchestration_media, planner, renders, storyboard, track_a_mix
from app.harness.model_router import resolve_routes
from app.harness.orchestration_inputs import Trend, evidence_card
from app.integrations.plugin_contracts import CostReport
from app.main import app
from app.models import AuditEvent, OrchestratorRun, OrchestratorStep, PlannerAttempt
from app.workers.tasks import celery_app


def cmd(**fields):
    return {"request_id": str(uuid4()), **fields}


def create(**fields):
    return cmd(goal="验证素材及成片流程", **fields)


class Flow:
    def __init__(self, workspace):
        self.c, self.h, self.guest, self.name, self.pid, self.session = workspace
        self.base = f"projects/{self.pid}/orchestrator/runs"

    def post(self, path, body, code=200, headers=None):
        r = self.c.post(path, headers=headers or self.h, json=body)
        assert r.status_code == code, r.text
        return r.json()

    def start(self, **values):
        self.body = create(**values)
        run = self.post(self.base, self.body, 201)
        self.path = f"{self.base}/{run['id']}"
        return run

    def advance(self, code=200):
        return self.post(self.path + "/advance", cmd(), code)

    def resolve(self, gate, decision="approve", code=200, **values):
        return self.post(
            self.path + "/gates/resolve", cmd(gate=gate, decision=decision, **values), code
        )

    def item(self, source="manual_url"):
        return self.post(
            f"projects/{self.pid}/research-items",
            {"source_url": "https://example.org/" + str(uuid4()), "source_type": source},
            200,
        )["id"]


@pytest.fixture
def flow(workspace):
    return Flow(workspace)


def test_permissions_idempotency_and_frozen_snapshot(flow):
    f = flow
    c = f.c
    assert c.post(f.base, json=create()).status_code == 401
    c.put(f"projects/{f.pid}/members", headers=f.h, json={"username": f.name, "role": "member"})
    run = f.start(track="b", research_item_id=f.item())
    assert run["status"] == "planned" and run["steps"][0]["step_key"] == "trend_validation"
    assert f.post(f.base, f.body, 201)["id"] == run["id"]
    f.post(f.base, {**f.body, "track": "a"}, 409)
    advance = cmd()
    w = f.post(f.path + "/advance", advance)
    assert w["status"] == "waiting_gate" and w["current_gate"] == "G1"
    assert f.post(f.path + "/advance", advance) == w
    f.advance(409)
    f.resolve("G3", code=409)
    assert c.get(f.path, headers=f.guest).status_code == 200
    assert len(c.get(f.base, headers=f.guest).json()) == 1
    for path, body in [
        (f.base, create()),
        (f.path + "/advance", cmd()),
        (f.path + "/gates/resolve", cmd(gate="G1", decision="approve")),
        (f.path + "/cancel", cmd()),
    ]:
        f.post(path, body, 403, f.guest)
    other = f.post("projects", {"name": "other", "product": "demo"}, 201)["id"]
    other_path = f.path.replace(f.pid, other)
    assert c.get(other_path, headers=f.h).status_code == 404
    f.post(other_path + "/advance", cmd(), 404)
    f.post(other_path + "/cancel", cmd(), 404)
    f.post(other_path + "/gates/resolve", cmd(gate="G1", decision="approve"), 404)
    f.post(f.base.replace(f.pid, other), create(research_item_id=f.body["research_item_id"]), 404)
    assert c.patch(
        f"projects/{f.pid}", headers=f.h, json={"pack_config": {"locale": "fr"}}
    ).is_success
    assert c.get(f.path, headers=f.h).json()["pack_snapshot"] == run["pack_snapshot"]
    cancel = cmd()
    for _ in range(2):
        assert f.post(f.path + "/cancel", cancel)["status"] == "cancelled"
    f.advance(409)
    with f.session() as db:
        assert db.scalar(select(func.count()).select_from(OrchestratorRun)) == 1
        assert db.scalar(select(func.count()).select_from(OrchestratorStep)) == len(run["steps"])
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .filter_by(action="orchestrator.cancelled")
            )
            == 1
        )


@pytest.mark.parametrize("source", ["viral_pool", "manual_url"])
def test_dual_entry_trend_gate(flow, source):
    f = flow
    rid = f.item(source)
    w = f.start(research_item_id=rid, auto_advance=True)
    card = w["context_json"]["trend_validation"]
    assert w["current_gate"] == "G1" and card["recommendation"] == "HOLD_NEED_DATA"
    assert card["source_type"] == source and card["source_id"] == rid
    assert card["creator_breadth"] is None and "independent_creators" in card["UNKNOWN"]
    assert w["context_json"]["input_check"]["MISSING"]["blocking"] == ["asset_version_id"]
    approve = cmd(gate="G1", decision="approve", note="只试一个版本")
    for _ in range(2):
        row = f.post(f.path + "/gates/resolve", approve)
        assert row["status"] == "running" and row["current_gate"] is None
    f.post(f.path + "/gates/resolve", {**approve, "decision": "reject"}, 409)
    assert f.advance()["current_gate"] == "INPUT"
    assert f.resolve("INPUT", "reject")["status"] == "cancelled"
    f.start(research_item_id=rid, auto_advance=True)
    assert f.resolve("G1", "reject")["status"] == "cancelled"


def test_revise_or_skip_and_contradiction(flow, upload):
    f = flow
    item = f.item()
    ref = upload()["version_id"]
    w = f.start(track="b", research_item_id=item, asset_version_id=ref, auto_advance=True)
    assert w["current_gate"] == "INPUT" and w["context_json"]["input_check"]["CONTRADICTORY"]
    real = f.c.get(f"projects/{f.pid}/research-items", headers=f.h).json()
    item = next(x["id"] for x in real if x["asset_version_id"] == ref)
    f.resolve("INPUT", inputs={"research_item_id": item})
    assert f.advance()["current_gate"] == "G1"
    f.resolve("G1", "revise", inputs={"trend": {"stale": True}})
    assert f.advance()["context_json"]["trend_validation"]["recommendation"] == "SKIP"
    f.resolve("G1", code=409)
    skipped = f.resolve("G1", skip=True)
    assert skipped["status"] == "completed" and all(
        s["status"] == "skipped" for s in skipped["steps"]
    )


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"independent_creators": 0}, "HOLD_NEED_DATA"),
        ({"attention": True, "commerce_signal": "weak"}, "HOOK_INSPIRATION_ONLY"),
        ({"remaining_days": 1, "lead_days": 2}, "SKIP"),
        (
            {
                "independent_creators": 3,
                "commerce_signal": "verified",
                "market": "US",
                "start": "2026-11-02",
                "end": "2026-11-09",
                "evidence": "confirmed orders",
                "product_match": True,
            },
            "GO_PILOT",
        ),
    ],
)
def test_trend_evidence(values, expected):
    card = evidence_card({"research_item_id": "test", "source_type": "manual_url"}, Trend(**values))
    assert card["recommendation"] == expected
    assert card["creator_breadth"] == values.get("independent_creators")
    assert {"FACT", "ESTIMATE", "ASSUMPTION", "UNKNOWN"} <= card.keys()


def authorize(waiting):
    w = waiting["context_json"]["waiting"]
    return dict(
        step_id=w["step_id"], reserve_cents=w["quote"]["reserve_cents"], allow_external=True
    )


def test_analysis_runs_only_after_budget_and_review(flow, analysis):
    f = flow
    path, _, queue, invoke, execute = analysis
    f.start(track="b", research_item_id=path.split("/")[1], auto_advance=True)
    f.resolve("G1")
    waiting = f.advance()
    assert waiting["current_gate"] == "BUDGET" and queue == []
    auth = authorize(waiting)
    f.resolve("BUDGET", code=409)
    f.resolve("BUDGET", authorization={**auth, "reserve_cents": 1}, code=409)
    budget = f"projects/{f.pid}/cost-budget"
    assert f.c.put(budget, headers=f.h, json={"limit_cents": 1}).is_success
    f.resolve("BUDGET", authorization=auth, code=409)
    assert not queue
    assert f.c.put(budget, headers=f.h, json={"limit_cents": 500}).is_success
    permit = cmd(gate="BUDGET", decision="approve", authorization=auth)
    for _ in range(2):
        assert f.post(f.path + "/gates/resolve", permit)["steps"][1]["status"] == "queued"
    assert len(queue) == 1 and not invoke.called
    assert f.advance()["steps"][1]["status"] == "queued"
    row = execute(str(queue[0]))
    assert row["status"] == "waiting_review"
    assert f.advance()["current_gate"] == "G1"
    f.resolve("G1", code=409)
    lock_analysis(f.c, f.h, str(queue[0]))
    done = f.resolve("G1")
    assert done["steps"][1]["cost_cents"] is not None
    assert f.advance()["context_json"]["waiting"]["missing"] == ["storyboard"]
    assert invoke.call_count == 1


def configure(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(
        settings,
        "orchestrator_models",
        {"approved": PlannerModel(provider="openai", model="offline-planner", reserve_cents=50)},
    )
    monkeypatch.setattr(settings, "orchestrator_api_key", SecretStr("offline-secret"))


def test_model_slot_whitelist(monkeypatch):
    routes = resolve_routes({})
    assert set(routes) == {"orchestrator", "vision_analyst", "creative_copy", "fast_utility"}
    assert routes["orchestrator"].model == "rules"
    configured = {"governance": {"model_slots": {"orchestrator": "approved"}}}
    with pytest.raises(HTTPException):
        resolve_routes(configured)
    configure(monkeypatch)
    assert resolve_routes(configured)["orchestrator"].reserve_cents == 50
    for override in (
        {"provider": "arbitrary"},
        {"url": "https://example.com"},
        {"api_key": "no"},
        {"model_slots": {"fast_utility": "approved"}},
        {"model_slots": {"orchestrator": {"url": "https://example.org"}}},
        {"model_slots": {"other": "ffmpeg"}},
        {"model_slots": {"creative_copy": "not-configured"}},
    ):
        with pytest.raises(HTTPException):
            resolve_routes({"governance": override})
    monkeypatch.setattr(get_settings(), "orchestrator_api_key", SecretStr(""))
    with pytest.raises(HTTPException):
        resolve_routes(configured)


@pytest.mark.parametrize("missing", [True, False])
def test_external_advice_uses_paid_registry(flow, analysis, monkeypatch, missing):
    f = flow
    configure(monkeypatch)
    monkeypatch.setattr(get_settings(), "creative_usd_cny_rate", "7.21")
    jobs = []
    monkeypatch.setattr(planner, "enqueue", jobs.append)
    called = []

    def offline(self, route, payload):
        assert set(payload) == {"track", "steps", "goal", "editable_assets"}
        called.append(route.model)
        return {"recommendation": "continue", "focus": "synthetic"}, CostReport(
            provider=route.provider,
            model=route.model,
            slot="orchestrator",
            input_tokens=37,
            amount_cents=None if missing else 37,
            needs_reconciliation=missing,
        )

    monkeypatch.setattr(planner.ExternalPlanner, "propose", offline)
    pack = {"governance": {"model_slots": {"orchestrator": "approved"}}}
    assert f.c.patch(f"projects/{f.pid}", headers=f.h, json={"pack_config": pack}).is_success
    w = f.start(track="b", research_item_id=analysis[0].split("/")[1], auto_advance=True)
    assert w["current_gate"] == "G1" and "offline-secret" not in str(w)
    f.resolve("G1")
    waiting = f.advance()
    assert waiting["context_json"]["waiting"]["quote"]["reserve_cents"] == 50
    f.resolve("BUDGET", authorization=authorize(waiting))
    assert len(jobs) == 1 and called == []
    with f.session() as db:
        planner.execute(db, jobs[0])
        planner.execute(db, jobs[0])
        attempt = db.get_one(PlannerAttempt, jobs[0])
        charge = str(attempt.charge_id)
    assert called == ["offline-planner"]
    w = f.advance()
    if missing:
        assert w["current_gate"] == "BUDGET"
        f.resolve("BUDGET", code=409)
        reconcile(f.c, f.h, charge, 8)
        w = f.resolve("BUDGET")
    assert w["current_gate"] == "G1"
    assert w["steps"][1]["cost_cents"] == (8 if missing else 267)
    f.resolve("G1")
    assert f.advance()["context_json"]["waiting"]["step"] == "analysis"


def test_a_proxy_scenes_inventory_review_and_immutable_publish(flow, track, upload, monkeypatch):
    f = flow
    path, base = track
    vid = base["asset_version_id"]
    item = path.split("/")[1]
    casts = []
    scenes = []
    mixes = []
    monkeypatch.setattr(orchestration_media, "send_proxy", lambda *args: casts.append(args))
    monkeypatch.setattr(orchestration_media, "send_scene", lambda *args: scenes.append(args))
    monkeypatch.setattr(track_a_mix, "enqueue", mixes.append)
    assert (
        celery_app.amqp.router.route({}, "video_workbench.orchestrator.scenes")["queue"].name
        == "track_a_mix"
    )
    assert (
        celery_app.amqp.router.route({}, "video_workbench.orchestrator.plan")["queue"].name
        == "video-workbench"
    )
    decode = {"segments": base["segments"], "inventory": [stock(vid)]}
    f.post(f.base, create(track="a", research_item_id=item, inputs={"preflight": decode}), 422)
    red = upload("red", scope="licensed_editable", url=None)["version_id"]
    decode["inventory"] = [stock(red)]
    start = f.start(
        track="a", research_item_id=item, inputs={"preflight": decode}, auto_advance=True
    )
    assert len(casts) == 1 and start["steps"][0]["status"] == "queued"
    assert f.advance()["steps"][0]["status"] == "queued" and len(casts) == 1
    store = app.dependency_overrides[assets.storage]()
    with f.session() as db:
        media_proxy.execute(db, store, *casts[0])
    assert f.advance()["steps"][0]["status"] == "completed"
    assert f.advance()["steps"][1]["status"] == "queued" and len(scenes) == 1
    with f.session() as db:
        orchestration_media.execute(db, store, *scenes[0])
        orchestration_media.execute(db, store, *scenes[0])
    w = f.advance()
    assert w["current_gate"] == "G1" and w["context_json"]["scenes"]
    assert w["context_json"]["preflight_code"] == 0 and not mixes
    preflight = w["steps"][2]["output_ref"]
    assert f.c.get(path, headers=f.h).json()["route"] is None
    f.resolve("G1")
    assert f.c.get(path, headers=f.h).json()["route"] == "A"
    assert f.advance()["current_gate"] == "INPUT"
    mix = {"shots": [{"slot": 1, "asset_version_id": red, "start_ms": 0}], "confirmed": True}
    f.resolve("INPUT", inputs={"mix": mix})
    queued = f.advance()
    assert len(mixes) == 1 and queued["steps"][3]["status"] == "queued"
    with f.session() as db:
        track_a_mix.execute(db, store, mixes[0])
    item = f.c.get(f"track-a/{preflight}/mixes", headers=f.h).json()["items"][0]
    assert f.advance()["current_gate"] == "G2"
    f.resolve("G2", code=409)
    f.post(url(item), approval(item))
    f.resolve("G2", code=409)
    f.post(url(item, "select"), selection(item))
    f.resolve("G2")
    assert f.advance()["current_gate"] == "G3"
    f.resolve("G3", code=409)
    cid = select_title(f.c, f.h, f.pid, item["output_version_id"])
    plan = approved(f.c, f.h, f"projects/{f.pid}/publishing", cid)
    result = f.resolve("G3", inputs={"publish_plan_id": plan["id"]})
    assert result["status"] == "completed"
    assert result["context_json"]["publish_digest"] == plan["digest"]
    assert all(
        step["status"] == "completed" and step["cost_cents"] == 0 for step in result["steps"]
    )
    assert len(mixes) == len(scenes) == len(casts) == 1
    f.advance(409)


def test_b_complete_authorized_pipeline(
    flow, analysis, story, draft, gateway, monkeypatch, tmp_path
):
    """Use real harness services with the project's existing synthetic provider/render fixtures."""
    f = flow
    monkeypatch.setitem(ARTIFACTS, "video", (tmp_path / "blue.mp4").read_bytes())
    item = analysis[0].split("/")[1]
    f.start(track="b", research_item_id=item, auto_advance=True, rewrite_title=True)
    f.resolve("G1")
    f.resolve("BUDGET", authorization=authorize(f.advance()))
    original = analysis[4](str(analysis[2][-1]))
    lock_analysis(f.c, f.h, original["id"])
    assert f.advance()["current_gate"] == "G1"
    f.resolve("G1")
    assert f.advance()["current_gate"] == "INPUT"
    fields = {k: story[1][k] for k in ("brief", "asset_version_ids", "brief_confirmed")}
    f.resolve("INPUT", inputs={"storyboard": fields})
    f.resolve("BUDGET", authorization=authorize(f.advance()))
    sid = story[2][-1]
    with f.session() as db:
        storyboard.execute(db, sid)
    result = f.c.get(f"video-analysis/{original['id']}/storyboards", headers=f.h).json()["runs"][0]
    assert result["id"] == str(sid)
    script = result["latest"]["id"]
    f.post(f"storyboards/{sid}/confirm", {"version_id": script, "confirmed": True})
    assert f.advance()["current_gate"] == "G1"
    f.resolve("G1")
    assert f.advance()["current_gate"] == "INPUT"
    f.resolve("INPUT", inputs={"render": {"script_version_id": script, "confirmed": True}})
    assert f.advance()["steps"][3]["status"] == "queued"
    rid = draft[2][-1]
    with f.session() as db:
        renders.execute(db, app.dependency_overrides[assets.storage](), rid)
    result = f.c.get(f"storyboards/{sid}/renders", headers=f.h).json()["runs"][0]
    assert f.advance()["current_gate"] == "G2"
    f.resolve("G2", code=409)
    f.post(f"renders/{rid}/review", event(result, "approved"))
    f.resolve("G2")
    path, quote, execute, queue, model = gateway(result["output_version_id"], True)
    assert f.advance()["current_gate"] == "INPUT"
    f.resolve(
        "INPUT",
        inputs={
            "title_rewrite": {
                "candidate_id": path.split("/")[-2],
                "direction": "scene",
                "digest": quote["digest"],
            }
        },
    )
    f.resolve("BUDGET", authorization=authorize(f.advance()))
    assert len(queue) == 1 and not model.called
    job = execute()
    assert f.advance()["current_gate"] == "G3"
    f.resolve("G3", code=409)
    accepted = f.post(path + "/" + job["id"] + "/decision", {**ACCEPT, "was_selected": True})
    f.resolve("G3")
    assert f.advance()["current_gate"] == "G3"
    candidate = accepted["result_candidate_id"]
    f.post(
        f"projects/{f.pid}/titles/candidates/{candidate}/decision",
        {"action": "select", "previous_selected_id": None},
    )
    plan = approved(f.c, f.h, f"projects/{f.pid}/publishing", candidate)
    final = f.resolve("G3", inputs={"publish_plan_id": plan["id"]})
    assert final["status"] == "completed"
    assert final["steps"][4]["cost_cents"] == 10
    assert all(s["status"] == "completed" for s in final["steps"])


def test_cancel_release_only_before_worker_claim(flow, analysis):
    f = flow
    path, _, queue, invoke, execute = analysis
    f.start(track="b", research_item_id=path.split("/")[1], auto_advance=True)
    f.resolve("G1")
    f.resolve("BUDGET", authorization=authorize(f.advance()))
    cancelled = f.post(f.path + "/cancel", cmd())
    assert (
        cancelled["status"] == "cancelled"
        and not cancelled["context_json"]["submitted_before_cancel"]
    )
    assert execute(str(queue[0]))["status"] == "failed"
    invoke.assert_not_called()
    summary = f.c.get(f"projects/{f.pid}/cost-summary", headers=f.h).json()
    assert summary["reserved_cents"] == summary["pending_count"] == 0


def test_cancel_unpriced_call_preserves_charge(flow, analysis):
    f = flow
    path, _, queue, invoke, execute = analysis
    invoke.side_effect = TimeoutError()
    f.start(track="b", research_item_id=path.split("/")[1], auto_advance=True)
    f.resolve("G1")
    f.resolve("BUDGET", authorization=authorize(f.advance()))
    assert execute(str(queue[0]))["status"] == "needs_reconciliation"
    assert f.advance()["current_gate"] == "BUDGET"
    cancelled = f.post(f.path + "/cancel", cmd())
    assert cancelled["context_json"]["submitted_before_cancel"] == [str(queue[0])]
    summary = f.c.get(f"projects/{f.pid}/cost-summary", headers=f.h).json()
    assert summary["pending_count"] == 1 and summary["reserved_cents"] == 100


def test_missing_inputs_and_client_override_rejected(flow):
    f = flow
    for field in ("provider", "model", "api_key", "url", "reserve_cents"):
        f.post(f.base, create(**{field: "client"}), 422)
    waiting = f.start(track="b", auto_advance=True)
    assert waiting["current_gate"] == "INPUT"
    f.resolve("INPUT", code=409)
    f.resolve("INPUT", inputs={"research_item_id": f.item()})
    w = f.advance()
    assert w["current_gate"] == "G1"
    f.resolve("G1", step_id=str(uuid4()), code=409)
    assert f.advance(409)


def test_authorization_rechecks_quote(flow, analysis, monkeypatch):
    f = flow
    f.start(research_item_id=analysis[0].split("/")[1], auto_advance=True)
    f.resolve("G1")
    auth = authorize(f.advance())
    f.resolve("BUDGET", authorization={**auth, "allow_external": False}, code=409)
    monkeypatch.setenv("CREATIVE_ANALYSIS_RESERVE_CENTS", "110")
    f.resolve("BUDGET", authorization=auth, code=409)
    assert not analysis[2] and not analysis[3].called
