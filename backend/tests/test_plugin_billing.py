"""Adapter and persisted ledger, including incomplete receipts with positive token usage."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from test_research import upload as upload
from test_video_analysis import analysis as analysis
from test_video_analysis import report

from app import projects
from app.core.config import get_settings
from app.harness import paid
from app.harness.plugin_billing import to_paid_usage
from app.integrations.plugin_contracts import CostReport
from app.models import AnalysisRun, PaidAttempt, StoryboardRun, TitleRewrite


def receipt(**fields):
    return CostReport(
        provider="synthetic",
        model="test",
        slot="vision_analyst",
        input_tokens=8,
        cached_input_tokens=3,
        output_tokens=5,
        request_id="req",
        **fields,
    )


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"amount_cents": 37}, (267, True, "usd_cny@7.21")),
        ({"currency": "CNY", "amount_cents": 37}, (37, False, "amount_cents")),
        (
            {"currency": "CNY", "amount_cents": 37, "pricing_source": "estimated"},
            (37, True, "estimated_cents"),
        ),
        ({"amount_cents": 0, "pricing_source": "zero_mock"}, (0, False, "zero_usd")),
        ({"currency": "CNY", "amount_cents": 0}, (0, False, "amount_cents")),
        ({"amount_cents": 37, "needs_reconciliation": True}, (None, False, "missing_receipt")),
        ({"amount_cents": None}, (None, False, "missing_receipt")),
        ({"amount_cents": 37, "pricing_source": "unknown"}, (None, False, "missing_receipt")),
    ],
)
def test_plugin_settlement(monkeypatch, fields, expected):
    monkeypatch.setattr(get_settings(), "creative_usd_cny_rate", "7.21")
    usage = to_paid_usage(receipt(**fields))
    assert usage["input_tokens"] == 8 and usage["output_tokens"] == 5
    assert usage["total_tokens"] == 13 and usage["cached_input_tokens"] == 3
    assert usage["request_id"] == "req"
    if usage["currency"] == "USD":
        assert "amount_cents" not in usage and "estimated_cents" not in usage
    if fields == {"amount_cents": 37}:
        assert usage["amount_usd"] == "0.37"
    assert paid._settlement(usage, 99) == expected


def test_unpriced_usd_is_not_the_reservation(monkeypatch):
    monkeypatch.setattr(get_settings(), "creative_usd_cny_rate", "")
    assert paid._settlement(to_paid_usage(receipt(amount_cents=37)), 99)[0] is None
    assert paid._settlement({"total_tokens": 13}, 99) == (99, True, "authorized_estimate")


def test_plugin_receipts_reach_cost_summary(workspace, analysis, monkeypatch):
    monkeypatch.setattr(get_settings(), "creative_usd_cny_rate", "7.21")
    client, owner, _, _, pid, _ = workspace
    path, data, _, invoke, execute = analysis
    for fields, status in [
        ({"amount_cents": 37}, "waiting_review"),
        ({"currency": "CNY", "amount_cents": 12}, "waiting_review"),
        ({"currency": "CNY", "amount_cents": 5, "pricing_source": "estimated"}, "waiting_review"),
        ({"amount_cents": 0, "pricing_source": "zero_mock"}, "waiting_review"),
        ({"amount_cents": None}, "needs_reconciliation"),
    ]:
        invoke.return_value = report(), to_paid_usage(receipt(**fields))
        queued = client.post(path, headers=owner, json={**data, "request_key": str(uuid4())})
        assert queued.status_code == 202, queued.text
        result = execute(queued.json()["id"])
        assert result["status"] == status
    summary = client.get(f"projects/{pid}/cost-summary", headers=owner).json()
    assert summary["confirmed_cents"] == 12 and summary["estimated_cents"] == 272
    assert summary["pending_count"] == 1 and summary["reserved_cents"] > 0


def test_paid_registry_accepts_explicit_new_types_only(monkeypatch):
    class SyntheticAttempt(PaidAttempt):
        pass

    with pytest.raises(HTTPException) as unknown:
        projects.paid_kind(SyntheticAttempt)
    assert unknown.value.status_code == 409
    monkeypatch.setitem(projects.PAID_RUN_REGISTRY, "synthetic", SyntheticAttempt)
    for kind, table in {
        "analysis": AnalysisRun,
        "storyboard": StoryboardRun,
        "title_rewrite": TitleRewrite,
        "synthetic": SyntheticAttempt,
    }.items():
        assert projects.paid_kind(table) == kind and projects.paid_table(kind) is table
