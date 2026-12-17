"""Exercise the real MP4, review and ledger paths without contacting a paid service."""

import secrets
from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from test_research import upload as upload

from app.harness import video_analysis as service
from app.integrations import video_analysis as provider
from app.integrations.storage import LocalStorage
from app.models import AssetVersion, AuditEvent, now

MODEL = "gemini-3.7-flash"


def report(*, uncertain=True):
    return {
        "hook": "绿色画面",
        "summary": "单镜展示",
        "adaptation": "验证背景颜色的影响",
        "shots": [
            {
                "start_ms": 0,
                "end_ms": 1000,
                "visual": "绿色画面",
                "dialogue": "",
                "subtitle": "",
                "transition": "",
                "audio": "无音轨",
                "rhythm": "静止",
                "purpose": "展示",
                "hypothesis": "绿色背景可能吸引注意",
                "uncertain": uncertain,
            }
        ],
    }


@pytest.fixture
def analysis(workspace, upload, tmp_path, monkeypatch):
    c, owner, _, _, pid, session = workspace
    monkeypatch.setitem(provider.ModelSettings.model_config, "env_file", None)
    monkeypatch.setitem(provider.MediaSettings.model_config, "env_file", None)
    monkeypatch.delenv("TRACK_B_MEDIA_SIGNING_KEY", raising=False)
    monkeypatch.setenv("TRACK_B_MEDIA_SIGNING_KEY_FILE", str(tmp_path / "preview.key"))
    monkeypatch.delenv("SWANYO_API_KEY_FILE", raising=False)
    monkeypatch.setenv("SWANYO_API_KEY", secrets.token_hex(32))
    monkeypatch.setenv("SWANYO_BASE_URL", "https://model.swanyo.com/v1")
    monkeypatch.setenv("SWANYO_ANALYSIS_MODEL", MODEL)
    monkeypatch.setenv("CREATIVE_ANALYSIS_RESERVE_CENTS", "100")
    monkeypatch.setenv("CREATIVE_PROVIDER", "swanyo")

    queue = []
    invoke = Mock(return_value=(report(), {"total_tokens": 73, "amount_usd": "0.001"}))
    monkeypatch.setattr(service, "enqueue", queue.append)
    monkeypatch.setattr(provider, "analyze", invoke)
    asset = upload()
    item = c.get(f"projects/{pid}/research-items", headers=owner).json()[0]
    assert item["asset_version_id"] == asset["version_id"]
    response = c.put(f"projects/{pid}/cost-budget", headers=owner, json={"limit_cents": 500})
    assert response.status_code == 200
    path = f"research-items/{item['id']}/video-analysis"
    data = {
        "request_key": str(uuid4()),
        "asset_version_id": asset["version_id"],
        "approved_provider": "swanyo",
        "approved_model": MODEL,
        "approved_reserve_cents": 100,
        "allow_external": True,
    }

    def execute(run_id):
        with session() as db:
            service.execute(db, LocalStorage(tmp_path / "files"), UUID(run_id))
        return c.get(path, headers=owner).json()["runs"][0]

    return path, data, queue, invoke, execute


def test_permissions_version_consent_and_budget(workspace, analysis, monkeypatch):
    c, owner, guest, name, pid, _ = workspace
    path, data, queue, invoke, _ = analysis
    assert c.get(path).status_code == 401
    assert c.get(path, headers=guest).status_code == 404
    assert c.post(path, headers=guest, json=data).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.get(path, headers=guest).status_code == 200
    assert c.post(path, headers=guest, json=data).status_code == 403
    for change, status in [
        ({"allow_external": False}, 422),
        ({"allow_external": 1}, 422),
        ({"approved_provider": "other"}, 422),
        ({"approved_model": "gemini-3.6-flash"}, 409),
        ({"approved_reserve_cents": 1}, 409),
        ({"asset_version_id": str(uuid4())}, 409),
    ]:
        assert c.post(path, headers=owner, json={**data, **change}).status_code == status
    link = c.post(
        f"projects/{pid}/research-items",
        headers=owner,
        json={"source_url": "https://example.org/no-file"},
    ).json()
    missing = f"research-items/{link['id']}/video-analysis"
    assert c.post(missing, headers=owner, json=data).status_code == 409
    with monkeypatch.context() as disabled:
        disabled.delenv("SWANYO_API_KEY")
        assert c.get(path, headers=owner).json()["configured"] is False
        assert c.post(path, headers=owner, json=data).status_code == 503
    c.put(f"projects/{pid}/cost-budget", headers=owner, json={"limit_cents": 99})
    assert c.post(path, headers=owner, json=data).status_code == 409
    panel = c.get(path, headers=owner).json()
    assert panel["runs"] == queue == []
    assert panel["budget"]["reserved_cents"] == 0
    invoke.assert_not_called()


def test_delivery_idempotency_and_reconciliation(workspace, analysis, tmp_path):
    c, owner, guest, name, pid, session = workspace
    path, data, queue, invoke, execute = analysis
    submit = c.post(path, headers=owner, json=data)
    assert submit.status_code == 202
    run = submit.json()
    assert run["status"] == "queued"
    assert c.post(path, headers=owner, json=data).json()["id"] == run["id"]
    altered = {**data, "approved_reserve_cents": 200}
    assert c.post(path, headers=owner, json=altered).status_code == 409
    assert queue == [UUID(run["id"])]
    assert c.get(path, headers=owner).json()["budget"]["reserved_cents"] == 100
    another = {**data, "request_key": str(uuid4())}
    assert c.post(path, headers=owner, json=another).status_code == 409
    invoke.assert_not_called()

    forged = {"event_key": "analysis:" + run["id"], "tool": MODEL, "evidence": "duplicate"}
    assert c.post(f"projects/{pid}/cost-entries", headers=owner, json=forged).status_code == 409
    result = execute(run["id"])
    assert result["status"] == "waiting_review" and result["report"] == report()
    assert result["confirmed_report"] is None and result["usage"]["total_tokens"] == 73
    assert execute(run["id"]) == result
    invoke.assert_called_once()
    assert invoke.call_args.args[:2] == ((tmp_path / "green.mp4").read_bytes(), 1000)
    assert c.post(path, headers=owner, json=data).json()["id"] == run["id"]

    entries = c.get(f"projects/{pid}/cost-entries", headers=owner).json()
    assert len(entries) == 1 and entries[0]["id"] == result["charge_id"]
    assert entries[0]["amount_cents"] == 100 and entries[0]["billing_status"] == "estimated"
    before = c.get(path, headers=owner).json()["budget"]
    assert before["pending_count"] == before["reserved_cents"] == 0
    assert before["estimated_cents"] == 100 and before["confirmed_cents"] == 0
    assert before["available_cents"] == 400
    budget = f"projects/{pid}/cost-budget"
    assert c.put(budget, headers=owner, json={"limit_cents": 99}).status_code == 409
    with session() as db:
        actions = db.scalars(select(AuditEvent.action).where(AuditEvent.project_id == UUID(pid)))
        events = list(actions)
    assert events.count("budget.reserved") == events.count("charge.recorded") == 1

    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"})
    review = f"cost-entries/{result['charge_id']}/reconcile"
    charge = {"request_key": "bill", "expected_revision": 0, "amount_cents": 2, "reason": "test"}
    assert c.post(review, headers=guest, json=charge).status_code == 403
    for _ in range(2):
        assert c.post(review, headers=owner, json=charge).json()["revision"] == 1
    after = c.get(f"projects/{pid}/cost-summary", headers=owner).json()
    assert after["pending_count"] == after["reserved_cents"] == 0
    assert after["estimated_cents"] == 0
    assert after["available_cents"] == 498 and after["confirmed_cents"] == 2
    assert c.get(path, headers=owner).json()["runs"] == [result]
    assert c.post(path, headers=owner, json=another).status_code == 202


def test_confirm_keeps_provider_report_and_manual_history(workspace, analysis):
    c, owner, guest, name, pid, _ = workspace
    path, data, _, invoke, execute = analysis
    manual = path.replace("/video-analysis", "/versions")
    note = {
        "request_key": str(uuid4()),
        "previous_version": 0,
        "segments": [{"start_ms": 0, "end_ms": 1000, "observation": "独立标注"}],
    }
    saved = c.post(manual, headers=owner, json=note).json()
    run_id = c.post(path, headers=owner, json=data).json()["id"]
    confirm = f"video-analysis/{run_id}/confirm"
    edited = report(uncertain=False)
    edited["shots"][0]["visual"] = "绿色纯色背景"
    body = {"report": edited, "confirmed": True}
    assert c.post(confirm, headers=owner, json=body).status_code == 409
    execute(run_id)
    assert c.post(confirm, headers=guest, json=body).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.post(confirm, headers=guest, json=body).status_code == 403
    assert c.post(confirm, headers=owner, json={**body, "confirmed": False}).status_code == 422
    shot = edited["shots"][0]
    for invalid in [
        report(),
        {**edited, "hook": "bad\x00text"},
        {**edited, "shots": [{**shot, "end_ms": 999}]},
        {**edited, "shots": [{**shot, "end_ms": 500}, {**shot, "start_ms": 501}]},
        {**edited, "shots": [{**shot, "end_ms": 500}, {**shot, "start_ms": 499}]},
    ]:
        assert c.post(confirm, headers=owner, json={**body, "report": invalid}).status_code == 422
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"})
    locked = c.post(confirm, headers=guest, json=body).json()
    assert locked["status"] == "confirmed" and locked["confirmed_at"]
    assert locked["confirmed_by"] == c.get("auth/me", headers=guest).json()["id"]
    assert locked["report"] == report() and locked["confirmed_report"] == edited
    assert c.post(confirm, headers=guest, json=body).json() == locked
    body["report"]["summary"] = "覆盖"
    assert c.post(confirm, headers=owner, json=body).status_code == 409
    assert c.get(path, headers=owner).json()["runs"] == [locked]
    assert c.get(manual, headers=owner).json() == [saved]
    invoke.assert_called_once()


@pytest.mark.parametrize("failure", ["rate_limit", "invalid_output"])
def test_uncertain_cost_keeps_reservation_until_verified(workspace, analysis, failure):
    c, owner, _, _, _, _ = workspace
    path, data, _, invoke, execute = analysis
    if failure == "rate_limit":
        invoke.side_effect = provider.CreativeAIError(
            "限流", submitted=True, usage={"http_status": 429}
        )
    else:
        bad = report()
        bad["shots"][0]["end_ms"] = 1001
        invoke.return_value = bad, {}  # Invalid response without a billing receipt.
    run_id = c.post(path, headers=owner, json=data).json()["id"]
    row = execute(run_id)
    assert row["status"] == "needs_reconciliation" and row["report"] is None
    assert row["charge_id"] and row["error"]
    assert execute(run_id) == row
    before = c.get(path, headers=owner).json()["budget"]
    assert before["pending_count"] == 1 and before["reserved_cents"] == 100
    retry = {**data, "request_key": str(uuid4())}
    assert c.post(path, headers=owner, json=retry).status_code == 409
    review = f"cost-entries/{row['charge_id']}/reconcile"
    charge = {"request_key": "bill", "expected_revision": 0, "amount_cents": 0, "reason": "test"}
    assert c.post(review, headers=owner, json=charge).status_code == 200
    panel = c.get(path, headers=owner).json()
    assert panel["budget"]["available_cents"] == 500
    assert panel["runs"][0]["status"] == "failed"
    invoke.assert_called_once()


@pytest.mark.parametrize("change", ["revoke", "tamper", "price"])
def test_changes_before_dispatch_release_without_calling_model(
    workspace, analysis, tmp_path, monkeypatch, change
):
    c, owner, guest, name, pid, session = workspace
    path, data, _, invoke, execute = analysis
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "editor"})
    run_id = c.post(path, headers=guest, json=data).json()["id"]
    if change == "revoke":
        assert c.delete(f"{members}/{name}", headers=owner).status_code == 204
    elif change == "tamper":
        with session() as db:
            key = db.get_one(AssetVersion, UUID(data["asset_version_id"])).storage_key
        source = tmp_path / "files" / key
        raw = source.read_bytes()
        source.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    else:
        monkeypatch.setenv("CREATIVE_ANALYSIS_RESERVE_CENTS", "101")
    row = execute(run_id)
    assert row["status"] == "failed" and row["charge_id"] is None
    assert c.get(f"projects/{pid}/cost-entries", headers=owner).json() == []
    assert c.get(path, headers=owner).json()["budget"]["available_cents"] == 500
    invoke.assert_not_called()


def test_recover_requeues_only_unclaimed_before_expiry(workspace, analysis, monkeypatch):
    c, owner, _, _, _, session = workspace
    path, data, _, invoke, execute = analysis
    run_id = c.post(path, headers=owner, json=data).json()["id"]
    with session() as db:
        assert service.recover(db) == []
        monkeypatch.setattr(service, "now", lambda: now() + timedelta(minutes=2))
        assert service.recover(db) == [UUID(run_id)]
        monkeypatch.setattr(service, "now", lambda: now() + service.QUEUE_TTL)
        assert service.recover(db) == []
    # A broker can still deliver an old message after recovery released the funds.
    row = execute(run_id)
    assert row["status"] == "failed" and row["charge_id"] is None
    assert c.get(path, headers=owner).json()["budget"]["reserved_cents"] == 0
    invoke.assert_not_called()


def test_lost_worker_never_resubmits_an_inflight_attempt(workspace, analysis, monkeypatch):
    c, owner, _, _, pid, session = workspace
    path, data, _, invoke, execute = analysis
    run_id = c.post(path, headers=owner, json=data).json()["id"]
    # Simulate process exit after the running transaction, before storing a response.
    invoke.side_effect = SystemExit
    with pytest.raises(SystemExit):
        execute(run_id)
    assert execute(run_id)["status"] == "running"
    with session() as db:
        assert service.recover(db) == []
        monkeypatch.setattr(service, "now", lambda: now() + service.RUN_TTL + timedelta(seconds=1))
        assert service.recover(db) == []
        assert service.recover(db) == []
    row = execute(run_id)
    assert row["status"] == "needs_reconciliation"
    entries = c.get(f"projects/{pid}/cost-entries", headers=owner).json()
    assert len(entries) == 1 and entries[0]["id"] == row["charge_id"]
    budget = c.get(path, headers=owner).json()["budget"]
    assert budget["pending_count"] == 1 and budget["reserved_cents"] == 100
    invoke.assert_called_once()


def test_revocation_during_media_read_blocks_dispatch(workspace, analysis, monkeypatch):
    c, owner, guest, name, pid, _ = workspace
    path, data, _, invoke, execute = analysis
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "editor"})
    rid = c.post(path, headers=guest, json=data).json()["id"]
    read = service.assets.copy_original

    def revoke_before_claim(*args):
        result = read(*args)
        assert c.delete(f"{members}/{name}", headers=owner).status_code == 204
        return result

    monkeypatch.setattr(service.assets, "copy_original", revoke_before_claim)
    result = execute(rid)
    assert result["status"] == "failed" and result["charge_id"] is None
    assert c.get(path, headers=owner).json()["budget"]["reserved_cents"] == 0
    invoke.assert_not_called()


def test_inline_limit_is_independent_and_checked_before_reserving(workspace, analysis, monkeypatch):
    c, owner, *_ = workspace
    path, data, _, invoke, _ = analysis
    monkeypatch.setattr(service.provider, "MAX_INLINE_MP4", 1)
    assert c.post(path, headers=owner, json=data).status_code == 413
    assert c.get(path, headers=owner).json()["budget"]["reserved_cents"] == 0
    invoke.assert_not_called()
