"""Synthetic G2 outputs, stub model, real scope, queue claim, ledger and immutable titles."""

from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from test_storyboard import reconcile
from test_titles import HISTORY, TAGS, approval, get, other_project, post, render_b, selection, url
from test_titles import analysis as analysis
from test_titles import draft as draft
from test_titles import first as first
from test_titles import locked as locked
from test_titles import plan as plan
from test_titles import routed as routed
from test_titles import setup_story as setup_story
from test_titles import story as story
from test_titles import upload as upload
from test_track_a_flow import setup_track

from app.harness import title_rewrite as service
from app.integrations import title_rewrite as provider
from app.integrations.video_analysis import CreativeAIError
from app.models import Project, TitleRewrite, now

ACCEPT = {"confirmed": True, "was_selected": False, "action": "accept"}
PICK = {"action": "select", "previous_selected_id": None}


@pytest.fixture
def track(workspace, upload):
    # These tests explicitly authorize a text job after the offline A-line review.
    return setup_track(workspace, upload)


@pytest.fixture
def gateway(workspace, monkeypatch):
    monkeypatch.setitem(provider.TitleSettings.model_config, "env_file", None)
    for key, value in dict(
        SWANYO_TITLE_MODEL="gpt-creative",
        SWANYO_TITLE_RESERVE_CENTS="10",
        SWANYO_API_KEY_FILE="",
        SWANYO_API_KEY="fixture-title-key",
        CREATIVE_PROVIDER="swanyo",
        SWANYO_BASE_URL="https://model.swanyo.com/v1",
    ).items():
        monkeypatch.setenv(key, value)
    queue = []
    model = Mock(return_value=({"title": "灯也装进背包了"}, {"total_tokens": 28}))
    monkeypatch.setattr(service, "dispatch", queue.append)
    monkeypatch.setattr(provider, "generate", model)
    c, owner, _, _, pid, session = workspace

    def setup(oid, selected=False):
        base = f"projects/{pid}"
        c.put(base + "/cost-budget", headers=owner, json={"limit_cents": 500}).raise_for_status()
        path = base + "/titles/candidates"
        original = post(
            c, owner, path, {"output_version_id": oid, "title": "随身带走一盏灯", "hashtags": TAGS}
        )
        path += "/" + original["id"]
        if selected:
            post(c, owner, path + "/decision", PICK)
        endpoint = path + "/rewrites"
        quote = get(c, owner, endpoint)
        assert quote["configured"] and not quote["blockers"] and quote["context"]["evidence"]
        data = {k: quote[k] for k in ("model", "digest", "provider", "reserve_cents")}
        data.update(direction="scene", request_id=str(uuid4()), confirmed=True)

        def execute():
            for _ in range(2):
                with session() as db:
                    service.execute(db, queue[-1])
            return get(c, owner, endpoint)["runs"][0]

        return endpoint, data, execute, queue, model

    return setup


def test_b_ai_preview_authorization_adopt_and_settle(workspace, locked, gateway, monkeypatch):
    c, owner, guest, user, pid, _ = workspace
    oid = render_b(c, owner, locked)
    path, data, execute, queue, model = gateway(oid, True)
    quote = get(c, owner, path)
    source = path.split("/")[-2]
    other = other_project(c, owner)
    assert c.get(f"{other}/candidates/{source}/rewrites", headers=owner).status_code == 404
    c.put(
        f"projects/{pid}/members", headers=owner, json={"username": user, "role": "member"}
    ).raise_for_status()
    assert c.get(path, headers=guest).status_code == 403
    post(c, guest, path, data, 403)
    with monkeypatch.context() as settings:
        settings.setenv("SWANYO_TITLE_RESERVE_CENTS", "0")
        assert not get(c, owner, path)["configured"]
        post(c, owner, path, data, 503)
    post(c, owner, path, {**data, "confirmed": False}, 422)
    for change in ({"digest": "a" * 64}, {"model": "gpt-else"}, {"reserve_cents": 9}):
        post(c, owner, path, {**data, **change}, 409)
    assert not queue
    job = post(c, owner, path, data, 202)
    assert job["status"] == "queued" and post(c, owner, path, data, 202)["id"] == job["id"]
    post(c, owner, path, {**data, "direction": "natural"}, 409)
    post(c, owner, path, {**data, "request_id": str(uuid4())}, 409)
    assert queue == [UUID(job["id"])] and not model.called
    assert get(c, owner, path)["budget"]["reserved_cents"] == 10
    result = execute()
    model.assert_called_once()
    assert model.call_args.args[:2] == (quote["context"], "scene")
    assert set(quote["context"]) == {"evidence", "title", "tags", "forbidden", "product"}
    assert oid not in str(quote["context"])
    assert result["status"] == "waiting_review" and result["issues"] == []
    entries = f"projects/{pid}/cost-entries"
    key = "title_rewrite:" + job["id"]
    charges = [e for e in get(c, owner, entries) if e["event_key"] == key]
    assert len(charges) == 1 and charges[0]["amount_cents"] == 10
    assert charges[0]["billing_status"] == "estimated"
    post(c, owner, entries, {"event_key": key, "tool": data["model"], "evidence": "duplicate"}, 409)
    decision = path + "/" + job["id"] + "/decision"
    post(c, owner, decision, ACCEPT, 409)
    post(c, owner, decision, {**ACCEPT, "confirmed": False}, 422)
    library = f"projects/{pid}/titles"
    assert get(c, owner, library)["candidates"][0]["status"] == "selected"
    confirmed = post(c, owner, decision, {**ACCEPT, "was_selected": True})
    assert confirmed["status"] == "confirmed"
    new = confirmed["result_candidate_id"]
    assert post(c, owner, path, data, 202)["result_candidate_id"] == new and len(queue) == 1
    assert get(c, owner, path)["runs"][0]["result_candidate_id"] == new
    post(c, owner, decision, {**ACCEPT, "was_selected": True}, 409)
    rows = {r["id"]: r for r in get(c, owner, library)["candidates"]}
    assert (
        rows[source]["status"] == "superseded"
        and rows[source]["title"] == quote["context"]["title"]
    )
    assert rows[new]["source"] == "ai" and rows[new]["status"] == "active"
    assert rows[new]["title"] == result["text"] and rows[new]["hashtags"] == TAGS
    assert rows[new]["previous_id"] == source and rows[new]["version"] == 2
    assert rows[new]["output_version_id"] == oid and rows[new]["evidence"]
    assert get(c, owner, path)["budget"]["pending_count"] == 0
    reconcile(c, owner, result["charge_id"], 2)
    assert get(c, owner, path)["budget"]["reserved_cents"] == 0
    post(c, owner, f"{library}/candidates/{new}/decision", PICK)


def test_a_risky_duplicate_and_discard(workspace, first, gateway):
    c, owner, _, _, pid, _ = workspace
    post(c, owner, url(first), approval(first))
    post(c, owner, url(first, "select"), selection(first))
    path, data, execute, _, model = gateway(first["output_version_id"])
    library = f"projects/{pid}/titles"
    post(c, owner, library + "/import", {"kind": "history", "content": HISTORY})
    for text in [
        "Restocked for $5",
        "治近视",
        "Cup ready",
        "Pick a spot for a lamp",
        "随身带走一盏灯",
    ]:
        model.return_value = ({"title": text}, {"amount_cents": 1})
        job = post(c, owner, path, {**data, "request_id": str(uuid4())}, 202)
        result = execute()
        assert result["text"] == text and result["issues"]
        decision = path + "/" + job["id"] + "/decision"
        post(c, owner, decision, ACCEPT, 422)
        reconcile(c, owner, result["charge_id"], 1)
        post(c, owner, path, {**data, "request_id": str(uuid4())}, 409)
        assert post(c, owner, decision, {**ACCEPT, "action": "discard"})["status"] == "discarded"
    assert len(get(c, owner, library)["candidates"]) == 1


def test_a_new_output_or_changed_authorization_never_sends(
    workspace, first, track, gateway, monkeypatch
):
    c, owner, _, _, pid, session = workspace
    post(c, owner, url(first), approval(first))
    post(c, owner, url(first, "select"), selection(first))
    path, data, execute, queue, model = gateway(first["output_version_id"])
    post(c, owner, path, data, 202)
    with monkeypatch.context() as settings:
        settings.setenv("SWANYO_TITLE_MODEL", "gpt-other")
        assert execute()["status"] == "failed"
    post(c, owner, path, {**data, "request_id": str(uuid4())}, 202)
    check, preflight = track
    post(
        c,
        owner,
        check,
        {**preflight, "request_key": str(uuid4()), "previous_run_id": first["run_id"]},
    )
    with session() as db:
        service.execute(db, queue[-1])
        assert db.get_one(TitleRewrite, queue[-1]).status == "failed"
    model.assert_not_called()
    assert get(c, owner, f"projects/{pid}/cost-budget")["reserved_cents"] == 0
    assert not get(c, owner, f"projects/{pid}/cost-entries")


def test_b_stale_draft_billing_and_lost_attempt(workspace, locked, gateway):
    c, owner, _, _, pid, session = workspace
    path, data, execute, queue, model = gateway(render_b(c, owner, locked))
    job = post(c, owner, path, data, 202)
    result = execute()
    with session() as db, db.begin():
        project = db.get_one(Project, UUID(pid))
        project.forbidden = [*project.forbidden, "背包"]
    preview = get(c, owner, path)
    assert preview["runs"][0]["stale"]
    decision = path + "/" + job["id"] + "/decision"
    post(c, owner, decision, ACCEPT, 409)
    post(c, owner, decision, {**ACCEPT, "action": "discard"})
    data.update(digest=preview["digest"], request_id=str(uuid4()))
    assert get(c, owner, path)["budget"]["pending_count"] == 0
    reconcile(c, owner, result["charge_id"], 1)
    model.side_effect = CreativeAIError("请求状态未知", submitted=True)
    post(c, owner, path, data, 202)
    failed = execute()
    assert failed["status"] == "needs_reconciliation" and failed["charge_id"]
    reconcile(c, owner, failed["charge_id"], 0)
    assert get(c, owner, path)["runs"][0]["status"] == "failed"
    post(c, owner, path, {**data, "request_id": str(uuid4())}, 202)
    with session() as db, db.begin():
        lost = db.get_one(TitleRewrite, queue[-1])
        lost.status, lost.started_at = "running", now() - timedelta(minutes=6)
    with session() as db:
        assert service.recover(db) == []
    assert execute()["status"] == "needs_reconciliation"
    assert model.call_count == 2


def test_ai_to_manual_keeps_trace_and_rechecks_risk(workspace, locked, gateway):
    c, owner, _, _, pid, _ = workspace
    oid = render_b(c, owner, locked)
    path, data, execute, _, _ = gateway(oid)
    run = post(c, owner, path, data, 202)
    text = execute()["text"]
    edit = dict(
        previous_id=path.split("/")[-2],
        output_version_id=oid,
        title=text,
        hashtags=TAGS,
        rewrite_id=run["id"],
    )
    save = f"projects/{pid}/titles/candidates"
    post(c, owner, save, edit, 422)
    post(c, owner, save, {**edit, "rewrite_id": str(uuid4())}, 409)
    result = post(c, owner, save, {**edit, "title": "Back in stock now"})
    assert result["source"] == "manual" and result["blockers"]
    post(c, owner, save + "/" + result["id"] + "/decision", PICK, 422)
    draft = get(c, owner, path)["runs"][0]
    assert draft["status"] == "edited" and draft["result_candidate_id"] == result["id"]


def test_ineligible_history_tags_never_reserve(workspace, locked, gateway):
    c, owner, _, _, pid, _ = workspace
    oid = render_b(c, owner, locked)
    _, data, _, queue, model = gateway(oid)
    path = f"projects/{pid}/titles"
    post(
        c,
        owner,
        path + "/import",
        {"kind": "history", "content": "title_id,title,product_id\nL1,便携灯装进背包,lamp\n"},
    )
    post(c, owner, path + "/match", {"product_id": "lamp", "output_version_id": oid})
    source = next(row for row in get(c, owner, path)["candidates"] if row["source"] == "match")
    endpoint = path + "/candidates/" + source["id"] + "/rewrites"
    quote = get(c, owner, endpoint)
    assert quote["blockers"]
    post(c, owner, endpoint, {**data, "digest": quote["digest"]}, 422)
    assert (
        not queue and not model.called and get(c, owner, endpoint)["budget"]["reserved_cents"] == 0
    )
