"""Use a real confirmed analysis, permission checks and ledger. No paid service calls."""

from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from test_research import upload as upload
from test_video_analysis import analysis as analysis
from test_video_analysis import report

from app.harness import storyboard as service
from app.harness.story_schema import Plan, review
from app.integrations import storyboard as provider
from app.models import AssetVersion, Project, StoryboardRun, now

MODEL = "gpt-6.2-astra"
CAPTION = "Three levels of light"


def reconcile(client, owner, charge_id, amount):
    data = {
        "request_key": str(uuid4()),
        "expected_revision": 0,
        "amount_cents": amount,
        "reason": "offline fixture",
    }
    for _ in range(2):
        result = client.post(f"cost-entries/{charge_id}/reconcile", headers=owner, json=data)
        assert result.status_code == 200 and result.json()["revision"] == 1


def lock_analysis(client, owner, analysis_id):
    edited = report(uncertain=False)
    edited["shots"][0]["subtitle"] = CAPTION
    response = client.post(
        f"video-analysis/{analysis_id}/confirm",
        headers=owner,
        json={"report": edited, "confirmed": True},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"


@pytest.fixture
def setup_story(workspace, analysis, upload, monkeypatch):
    c, owner, _, _, _, session = workspace
    path, data, _, _, analyze = analysis
    monkeypatch.setitem(provider.ScriptSettings.model_config, "env_file", None)
    monkeypatch.setenv("SWANYO_SCRIPT_MODEL", MODEL)
    monkeypatch.setenv("CREATIVE_SCRIPT_RESERVE_CENTS", "100")
    queue = []
    generate = Mock()
    monkeypatch.setattr(service, "enqueue", queue.append)
    monkeypatch.setattr(provider, "generate", generate)

    original = analyze(c.post(path, headers=owner, json=data).json()["id"])
    assert original["status"] == "waiting_review"
    asset = upload("blue", scope="internal_original", url=None)
    shot = {
        "reference_shot": 1,
        "duration_ms": 1000,
        "purpose": "说明便携性",
        "visual": "将灯放进背包",
        "voiceover": "",
        "subtitle": "随身带走",
        "asset_version_id": asset["version_id"],
        "claims": ["便携"],
        "acceptance_notes": "入包动作完整可见",
    }
    generate.return_value = {"shots": [shot]}, {"total_tokens": 19, "amount_usd": "0.0012"}
    start = {
        "request_key": str(uuid4()),
        "approved_provider": "swanyo",
        "approved_model": MODEL,
        "approved_reserve_cents": 100,
        "allow_external": True,
        "brief_confirmed": True,
        "asset_version_ids": [asset["version_id"]],
        "brief": {
            "product": "lamp",
            "claims": ["便携"],
            "forbidden": ["治近视"],
            "audience": "经常旅行的读者",
            "language": "中文",
            "duration_sec": 1,
            "aspect_ratio": "9:16",
            "content_format": "demo",
        },
    }
    url = f"video-analysis/{original['id']}/storyboards"

    def execute(run_id):
        with session() as db:
            service.execute(db, UUID(run_id))
        return c.get(url, headers=owner).json()["runs"][0]

    return original, url, start, queue, generate, execute


@pytest.fixture
def story(workspace, setup_story):
    c, owner, *_ = workspace
    original, url, data, queue, generate, execute = setup_story
    lock_analysis(c, owner, original["id"])
    reconcile(c, owner, original["charge_id"], 2)
    return url, data, queue, generate, execute


def test_requires_locked_analysis_and_settled_budget(workspace, setup_story):
    c, owner, _, _, pid, _ = workspace
    original, url, data, queue, generate, _ = setup_story
    assert c.post(url, headers=owner, json=data).status_code == 409
    lock_analysis(c, owner, original["id"])
    assert c.post(url, headers=owner, json=data).status_code == 409
    reconcile(c, owner, original["charge_id"], 2)
    assert c.put(f"projects/{pid}/cost-budget", headers=owner, json={"limit_cents": 101}).is_success
    assert c.post(url, headers=owner, json=data).status_code == 409
    panel = c.get(url, headers=owner).json()
    assert panel["budget"]["available_cents"] == 99
    assert panel["runs"] == queue == []
    generate.assert_not_called()


def test_submission_checks_permissions_facts_quote_and_assets(
    workspace, story, analysis, tmp_path, monkeypatch
):
    c, owner, guest, name, pid, _ = workspace
    url, data, queue, generate, _ = story
    assert c.get(url, headers=guest).status_code == 404
    assert c.post(url, headers=guest, json=data).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.get(url, headers=guest).status_code == 200
    assert c.post(url, headers=guest, json=data).status_code == 403

    # Another project owned by the same account still cannot supply this script's clips.
    other = c.post("projects", headers=owner, json={"name": "其他项目", "product": "lamp"})
    clip = (tmp_path / "blue.mp4").read_bytes()
    upload_data = {
        "project_id": other.json()["id"],
        "name": "other.mp4",
        "scope": "licensed_editable",
        "size_bytes": len(clip),
    }
    ticket = c.post("uploads", headers=owner, json=upload_data).json()["id"]
    headers = {**owner, "Content-Type": "video/mp4"}
    assert c.put(f"uploads/{ticket}/content", headers=headers, content=clip).status_code == 204
    foreign = c.post(f"uploads/{ticket}/complete", headers=owner).json()
    for ids in [[foreign["version_id"]], [analysis[1]["asset_version_id"]], []]:
        response = c.post(url, headers=owner, json={**data, "asset_version_ids": ids})
        assert response.status_code in (404, 409, 422)
    for altered in [
        {"allow_external": False},
        {"brief_confirmed": False},
        {"approved_model": "gpt-6-sol"},
        {"approved_reserve_cents": 1},
        {"brief": {**data["brief"], "claims": ["未确认的卖点"]}},
        {"brief": {**data["brief"], "forbidden": []}},
        {"brief": {**data["brief"], "product": "cup"}},
    ]:
        assert c.post(url, headers=owner, json={**data, **altered}).status_code in (409, 422)
    monkeypatch.setenv("CREATIVE_SCRIPT_RESERVE_CENTS", "0")
    panel = c.get(url, headers=owner).json()
    assert panel["configured"] is False
    assert c.post(url, headers=owner, json=data).status_code == 503
    assert panel["budget"]["reserved_cents"] == 0 and queue == []
    generate.assert_not_called()


def test_conflicting_claims_rejected_before_payment(workspace, story):
    c, owner, _, _, pid, session = workspace
    url, data, queue, generate, _ = story
    data["brief"].update(claims=["三档调光"], forbidden=["调 光"])
    with session() as db:
        project = db.get_one(Project, UUID(pid))
        project.claims, project.forbidden = ["三档调光"], ["调 光"]
        db.commit()
    result = c.post(url, headers=owner, json=data)
    assert result.status_code == 422 and "卖点包含禁词" in result.text
    page = c.get(url, headers=owner).json()
    assert page["budget"]["reserved_cents"] == 0 and page["runs"] == queue == []
    generate.assert_not_called()


def test_idempotent_submission_delivery_and_reconciliation(workspace, story, analysis):
    c, owner, _, _, pid, _ = workspace
    url, data, queue, generate, execute = story
    response = c.post(url, headers=owner, json=data)
    assert response.status_code == 202
    run = response.json()
    assert run["status"] == "queued" and run["latest"] is None
    assert run["brief"] == data["brief"] and run["asset_version_ids"] == data["asset_version_ids"]
    assert c.post(url, headers=owner, json=data).json() == run
    altered = {**data, "brief": {**data["brief"], "language": "英文"}}
    assert c.post(url, headers=owner, json=altered).status_code == 409
    other = {**data, "request_key": str(uuid4())}
    assert c.post(url, headers=owner, json=other).status_code == 409
    path, params, *_ = analysis
    fresh = {**params, "request_key": str(uuid4())}
    assert c.post(path, headers=owner, json=fresh).status_code == 409
    forged = {"event_key": "storyboard:" + run["id"], "tool": MODEL, "evidence": "duplicate"}
    assert c.post(f"projects/{pid}/cost-entries", headers=owner, json=forged).status_code == 409
    assert queue == [UUID(run["id"])]
    assert c.get(url, headers=owner).json()["budget"]["reserved_cents"] == 100
    generate.assert_not_called()

    result = execute(run["id"])
    assert result["status"] == "waiting_review" and result["usage"]["total_tokens"] == 19
    assert result["latest"]["version"] == 1 and result["latest"]["issues"] == []
    assert execute(run["id"]) == result
    assert c.post(url, headers=owner, json=data).json() == result
    assert c.post(url, headers=owner, json=other).status_code == 409
    generate.assert_called_once()
    charges = c.get(f"projects/{pid}/cost-entries", headers=owner).json()
    assert len(charges) == 2
    (pending,) = [row for row in charges if row["billing_status"] == "pending"]
    assert pending["id"] == result["charge_id"] and pending["tool"] == MODEL
    reconcile(c, owner, result["charge_id"], 4)
    panel = c.get(url, headers=owner).json()
    budget = panel["budget"]
    assert budget["confirmed_cents"] == 6 and budget["available_cents"] == 494
    assert budget["reserved_cents"] == budget["pending_count"] == 0
    assert panel["runs"] == [result]


def test_new_analysis_excludes_storyboard_while_queued(workspace, story, analysis):
    c, owner, *_ = workspace
    url, data, queue, generate, _ = story
    path, params, *_ = analysis
    fresh = {**params, "request_key": str(uuid4())}
    assert c.post(path, headers=owner, json=fresh).status_code == 202
    assert c.post(url, headers=owner, json=data).status_code == 409
    assert not queue
    generate.assert_not_called()


def test_draft_reviews_reject_unresolved_issues_and_preserve_versions(workspace, story):
    c, owner, guest, name, pid, _ = workspace
    url, data, _, generate, execute = story
    run_id = c.post(url, headers=owner, json=data).json()["id"]
    first = execute(run_id)["latest"]
    versions = f"storyboards/{run_id}/versions"
    confirm = f"storyboards/{run_id}/confirm"
    (shot,) = first["shots"]
    assert c.get(versions, headers=guest).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.get(versions, headers=guest).json() == [first]
    lock = {"version_id": first["id"], "confirmed": True}
    assert c.post(confirm, headers=guest, json=lock).status_code == 403
    unconfirmed = {**lock, "confirmed": False}
    assert c.post(confirm, headers=owner, json=unconfirmed).status_code == 422

    previous = first
    for change in [
        {"subtitle": "治近视"},
        {"voiceover": CAPTION},
        {"duration_ms": 700},
        {"claims": []},
    ]:
        revision = {
            "request_key": str(uuid4()),
            "previous_version": previous["version"],
            "shots": [{**shot, **change}],
        }
        assert c.post(versions, headers=guest, json=revision).status_code == 403
        response = c.post(versions, headers=owner, json=revision)
        assert response.status_code == 200
        previous = response.json()
        assert previous["issues"]
        assert c.post(versions, headers=owner, json=revision).json() == previous
        bad = {"version_id": previous["id"], "confirmed": True}
        assert c.post(confirm, headers=owner, json=bad).status_code == 409
    assert c.post(confirm, headers=owner, json=lock).status_code == 409

    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"})
    clean = {
        "request_key": str(uuid4()),
        "previous_version": previous["version"],
        "shots": [{**shot, "subtitle": "背包里的便携灯"}],
    }
    latest = c.post(versions, headers=guest, json=clean).json()
    assert not latest["issues"] and latest["version"] == previous["version"] + 1
    stale = {**clean, "request_key": str(uuid4())}
    assert c.post(versions, headers=owner, json=stale).status_code == 409
    assert c.get(versions + "?offset=0&limit=1", headers=guest).json() == [latest]
    accepted = {"version_id": latest["id"], "confirmed": True}
    locked = c.post(confirm, headers=guest, json=accepted).json()
    assert locked["status"] == "confirmed" and locked["latest"] == latest
    assert locked["confirmed_by"] == c.get("auth/me", headers=guest).json()["id"]
    assert c.post(confirm, headers=owner, json=lock).status_code == 409
    attempt = {**stale, "previous_version": latest["version"]}
    assert c.post(versions, headers=owner, json=attempt).status_code == 409
    history = c.get(versions, headers=owner).json()
    assert len(history) == latest["version"] and history[-1] == first
    generate.assert_called_once()


def test_recheck_editor_before_sending(workspace, story):
    c, owner, guest, name, pid, _ = workspace
    url, data, _, generate, execute = story
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "editor"})
    run_id = c.post(url, headers=guest, json=data).json()["id"]
    assert c.delete(f"{members}/{name}", headers=owner).status_code == 204
    row = execute(run_id)
    assert row["status"] == "failed" and row["charge_id"] is None
    assert c.get(url, headers=owner).json()["budget"]["available_cents"] == 498
    generate.assert_not_called()


@pytest.mark.parametrize("failure", ["429", "invalid_response"])
def test_unknown_cost_keeps_hold_until_admin_reconciles(workspace, story, failure):
    c, owner, *_ = workspace
    url, data, _, generate, execute = story
    if failure == "429":
        generate.side_effect = provider.CreativeAIError(
            "限流", submitted=True, usage={"http_status": 429}
        )
    else:
        generate.return_value = {"shots": []}, {"total_tokens": 12}
    run_id = c.post(url, headers=owner, json=data).json()["id"]
    failed = execute(run_id)
    assert failed["status"] == "needs_reconciliation" and failed["latest"] is None
    assert execute(run_id) == failed
    assert c.get(url, headers=owner).json()["budget"]["reserved_cents"] == 100
    retry = {**data, "request_key": str(uuid4())}
    assert c.post(url, headers=owner, json=retry).status_code == 409
    reconcile(c, owner, failed["charge_id"], 0)
    panel = c.get(url, headers=owner).json()
    assert panel["budget"]["available_cents"] == 498 and panel["runs"][0]["status"] == "failed"
    generate.assert_called_once()


def test_lost_storyboard_worker_cannot_replay_a_paid_attempt(workspace, story):
    c, owner, _, _, pid, session = workspace
    url, data, _, generate, execute = story
    run_id = c.post(url, headers=owner, json=data).json()["id"]
    with session() as db:
        run = db.get_one(StoryboardRun, UUID(run_id))
        run.created_at = now() - timedelta(minutes=2)
        db.commit()
        assert service.recover(db) == [UUID(run_id)]

    generate.side_effect = SystemExit
    with pytest.raises(SystemExit):
        execute(run_id)
    with session() as db:
        run = db.get_one(StoryboardRun, UUID(run_id))
        assert run.status == "running"
        run.started_at = now() - timedelta(minutes=6)
        db.commit()
        assert service.recover(db) == []
        assert service.recover(db) == []
    lost = execute(run_id)
    assert lost["status"] == "needs_reconciliation" and lost["latest"] is None
    budget = c.get(f"projects/{pid}/cost-budget", headers=owner).json()
    assert budget["pending_count"] == 1 and budget["reserved_cents"] == 100
    generate.assert_called_once()


def test_reference_reuploaded_under_new_id_is_not_a_production_clip(
    workspace, story, analysis, tmp_path
):
    c, owner, _, _, pid, _ = workspace
    url, data, queue, generate, _ = story
    clip = (tmp_path / "green.mp4").read_bytes()
    ticket = c.post(
        "uploads",
        headers=owner,
        json={
            "project_id": pid,
            "name": "renamed.mp4",
            "scope": "internal_original",
            "size_bytes": len(clip),
        },
    ).json()["id"]
    headers = {**owner, "Content-Type": "video/mp4"}
    assert c.put(f"uploads/{ticket}/content", headers=headers, content=clip).status_code == 204
    duplicate = c.post(f"uploads/{ticket}/complete", headers=owner).json()["version_id"]
    assert duplicate != analysis[1]["asset_version_id"]
    data["asset_version_ids"] = [duplicate]
    rejection = c.post(url, headers=owner, json=data)
    assert rejection.status_code == 422 and "结构参考片相同" in rejection.text
    assert not queue and not c.get(url, headers=owner).json()["budget"]["reserved_cents"]
    generate.assert_not_called()


@pytest.mark.parametrize(
    ("line", "left", "right", "blocked"),
    [
        ("三档调光", "先试试三档", "调光!", True),
        ("OPEN", "\uff2fp", "en", True),
        ("Red", "Stored", "a folded lamp.", False),
        ("Three levels of light", "Three levels", "of LIGHT.", True),
    ],
)
def test_copy_detection_across_cuts(line, left, right, blocked):
    clip = uuid4()
    base = dict(
        reference_shot=1,
        duration_ms=500,
        purpose="演示",
        visual="灯亮",
        voiceover="",
        asset_version_id=clip,
        claims=["便携"],
        acceptance_notes="可见",
    )
    plan = Plan(shots=[{**base, "subtitle": text} for text in (left, right)])
    brief = dict(duration_sec=1, forbidden=[], claims=["便携"], content_format="demo")
    pool = [dict(version_id=str(clip), duration_ms=500)]
    source = {"shots": [{"dialogue": line, "subtitle": ""}]}
    issues = review(plan, brief, [source], pool)
    assert bool(issues) == blocked
    if blocked:
        assert issues == ["字幕复用了参考原句。请改写。"]


def test_record_zero_tokens_and_reject_invalid_manual_bindings(workspace, story):
    c, owner, _, _, pid, _ = workspace
    url, data, _, generate, execute = story
    generate.return_value[1]["total_tokens"] = 0
    run_id = c.post(url, headers=owner, json=data).json()["id"]
    run = execute(run_id)
    (shot,) = run["latest"]["shots"]
    assert shot["mode"] == "real_clip" and run["request_key"] == data["request_key"]
    charges = c.get(f"projects/{pid}/cost-entries", headers=owner).json()
    entry = next(row for row in charges if row["id"] == run["charge_id"])
    assert "tokens 0" in entry["evidence"]
    versions = f"storyboards/{run_id}/versions"
    for invalid in [
        {"mode": "swap_object"},
        {"reference_shot": 2},
        {"asset_version_id": str(uuid4())},
        {"claims": ["未经证实"]},
    ]:
        body = {
            "request_key": str(uuid4()),
            "previous_version": 1,
            "shots": [{**shot, **invalid}],
        }
        assert c.post(versions, headers=owner, json=body).status_code == 422
    assert c.get(versions, headers=owner).json() == [run["latest"]]
    generate.assert_called_once()



@pytest.mark.parametrize(("duration_ms", "target"), [(499, 1), (800, 60)])
def test_infeasible_clip_durations_block_before_reserving(workspace, story, duration_ms, target):
    c, owner, _, _, _, session = workspace
    url, data, queue, generate, _ = story
    with session() as db:
        version = db.get_one(AssetVersion, UUID(data["asset_version_ids"][0]))
        version.duration_ms = duration_ms
        db.commit()
    data["brief"]["duration_sec"] = target
    assert c.post(url, headers=owner, json=data).status_code == 422
    result = c.get(url, headers=owner).json()
    assert result["budget"]["reserved_cents"] == 0 and result["runs"] == queue == []
    generate.assert_not_called()
