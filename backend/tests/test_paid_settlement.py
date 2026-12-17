"""Offline receipt handling. Exercise real queue/worker entry points with synthetic providers."""

from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from test_research import upload as upload
from test_storyboard import reconcile
from test_storyboard import setup_story as setup_story
from test_storyboard import story as story
from test_video_analysis import analysis as analysis
from test_video_analysis import report

from app import projects
from app.core.config import get_settings
from app.harness import paid
from app.integrations.video_analysis import CreativeAIError
from app.models import CostEntry, Reservation


def test_three_automatic_calls_release_without_manual_intervention(workspace, analysis):
    c, owner, _, _, pid, session = workspace
    path, data, _, invoke, execute = analysis
    for receipt in ({"amount_cents": 0}, {"amount_cents": 11}, {"estimated_cents": 7}):
        invoke.return_value = report(), receipt
        body = {**data, "request_key": str(uuid4())}
        queued = c.post(path, headers=owner, json=body)
        assert queued.status_code == 202, queued.text
        row = execute(queued.json()["id"])
        assert row["status"] == "waiting_review" and row["charge_id"]
        assert execute(row["id"]) == row
    assert invoke.call_count == 3
    summary = c.get(f"projects/{pid}/cost-summary", headers=owner).json()
    assert summary["pending_count"] == summary["reserved_cents"] == 0
    assert summary["confirmed_cents"] == 11 and summary["estimated_cents"] == 7
    assert summary["available_cents"] == 482 and not summary["pending_by_kind"]
    with session() as db:
        rows = db.scalars(select(Reservation).filter_by(project_id=UUID(pid))).all()
        assert len(rows) == 3 and all(row.released for row in rows)
    charges = c.get(f"projects/{pid}/cost-entries", headers=owner).json()
    assert len(charges) == 3
    assert {row["amount_cents"]: row["billing_status"] for row in charges} == {
        0: "confirmed",
        11: "confirmed",
        7: "estimated",
    }


def test_unresolved_analysis_blocks_only_analysis_and_keeps_hold(workspace, story, analysis):
    c, owner, _, _, pid, _ = workspace
    path, data, _, invoke, execute = analysis
    url, draft, _, generate, write = story
    invoke.side_effect = CreativeAIError("timeout", submitted=True)

    def start():
        return c.post(path, headers=owner, json={**data, "request_key": str(uuid4())})

    timed_out = execute(start().json()["id"])
    assert timed_out["status"] == "needs_reconciliation" and start().status_code == 409
    queued = c.post(url, headers=owner, json=draft)
    assert queued.status_code == 202
    result = write(queued.json()["id"])
    generate.assert_called_once()
    assert result["status"] == "waiting_review"
    summary = f"projects/{pid}/cost-summary"
    budget = c.get(summary, headers=owner).json()
    assert budget["pending_by_kind"] == {"analysis": 1}
    assert budget["reserved_cents"] == budget["estimated_cents"] == 100
    assert budget["confirmed_cents"] == 2 and budget["available_cents"] == 298
    reconcile(c, owner, timed_out["charge_id"], 5)
    assert c.get(summary, headers=owner).json()["available_cents"] == 393
    assert start().status_code == 202


@pytest.mark.parametrize("receipt", [None, {"request_id": "receipt-missing"}])
def test_saved_result_waits_for_missing_receipt_then_recovers(workspace, analysis, receipt):
    c, owner, *_ = workspace
    path, data, _, invoke, execute = analysis
    invoke.return_value = report(), receipt
    row = execute(c.post(path, headers=owner, json=data).json()["id"])
    assert row["status"] == "needs_reconciliation" and row["report"] == report()
    reconcile(c, owner, row["charge_id"], 9)
    page = c.get(path, headers=owner).json()
    assert page["runs"][0]["status"] == "waiting_review"
    assert page["budget"]["available_cents"] == 491 and page["budget"]["reserved_cents"] == 0
    invoke.assert_called_once()


def test_invalid_output_with_valid_cost_is_failed_but_settled(workspace, analysis):
    c, owner, _, _, pid, _ = workspace
    path, data, _, invoke, execute = analysis
    invoke.return_value = {"shots": []}, {"amount_cents": 600}
    row = execute(c.post(path, headers=owner, json=data).json()["id"])
    assert row["status"] == "failed" and not row["report"]
    balance = c.get(f"projects/{pid}/cost-summary", headers=owner).json()
    assert balance["confirmed_cents"] == 600 and balance["available_cents"] == 0
    assert balance["pending_count"] == balance["reserved_cents"] == 0
    assert (
        c.post(path, headers=owner, json={**data, "request_key": str(uuid4())}).status_code == 409
    )


def test_unregistered_kind_cannot_use_analysis_as_fallback(workspace, analysis, monkeypatch):
    c, owner, _, _, _, session = workspace
    path, data, _, invoke, execute = analysis
    invoke.side_effect = TimeoutError()
    row = execute(c.post(path, headers=owner, json=data).json()["id"])
    monkeypatch.delitem(projects.PAID_RUN_REGISTRY, "analysis")
    body = {"request_key": "check", "expected_revision": 0, "reason": "bill", "amount_cents": 1}
    res = c.post(f"cost-entries/{row['charge_id']}/reconcile", headers=owner, json=body)
    assert res.status_code == 409
    with session() as db:
        entry = db.get_one(CostEntry, UUID(row["charge_id"]))
        assert entry.amount_cents is None and entry.revision == 0
    with pytest.raises(HTTPException) as exc:
        projects.paid_table("unregistered")
    assert exc.value.status_code == 409


def test_decimal_rate_and_invalid_receipts(monkeypatch):
    monkeypatch.setattr(get_settings(), "creative_usd_cny_rate", "7.25")
    assert paid._settlement({"amount_usd": "0.010"}, 50) == (8, True, "usd_cny@7.25")
    assert paid._settlement({"amount_usd": "0.000"}, 50) == (0, False, "zero_usd")
    for value in (-1, 2.5, True, "1", 10**13):
        assert paid._settlement({"amount_cents": value}, 50)[0] is None
    assert paid._settlement({"total_tokens": 0}, 50)[0] is None
    for receipt in ({"total_tokens": 9}, {"input_tokens": 4, "output_tokens": 5}):
        assert paid._settlement(receipt, 50) == (50, True, "authorized_estimate")
