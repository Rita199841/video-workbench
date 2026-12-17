"""Command-line entry point for app.integrations.analytics."""

from __future__ import annotations

import argparse
from pathlib import Path

from .profiler import profile_metrics_file


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.integrations.analytics",
        description="Universal CSV/JSON content & commerce metrics profiler.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prof = sub.add_parser("profile", help="Profile a metrics CSV or JSON file.")
    prof.add_argument("input_file", type=Path)
    prof.add_argument("--out", type=Path)
    prof.add_argument("--total-cost-cents", type=int)
    prof.add_argument("--accepted-deliveries", type=int)
    prof.add_argument("--refund-offset-cents", type=int, default=0)
    prof.add_argument("--currency", default="USD")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "profile":
        return 1
    report = profile_metrics_file(
        args.input_file,
        total_cost_cents=args.total_cost_cents,
        accepted_deliveries=args.accepted_deliveries,
        refund_offset_cents=args.refund_offset_cents,
        currency=args.currency,
    )
    text = report.model_dump_json(indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0
