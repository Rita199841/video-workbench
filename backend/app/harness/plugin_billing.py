"""Normalize provider receipts without reserving funds or invoking a model."""

from app.integrations.plugin_contracts import CostReport


def to_paid_usage(report: CostReport) -> dict:
    """Only paid._settlement owns conversion into the CNY ledger."""
    usage = report.model_dump(exclude={"amount_cents", "needs_reconciliation"}, exclude_none=True)
    usage["total_tokens"] = report.input_tokens + report.output_tokens
    cents = report.amount_cents
    if (
        report.needs_reconciliation
        or cents is None
        or report.pricing_source == "unknown"
        or (report.pricing_source == "zero_mock" and cents != 0)
    ):
        usage["needs_reconciliation"] = True
    elif report.currency == "USD":
        usage["amount_usd"] = f"{cents // 100}.{cents % 100:02d}"
    elif report.pricing_source == "estimated":
        usage["estimated_cents"] = cents
    else:
        usage["amount_cents"] = cents
    return usage
