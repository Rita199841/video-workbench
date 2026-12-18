"""Universal CSV/JSON performance profiler without inventing missing data or causal claims."""

from __future__ import annotations

import csv
import json
import math
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

from .schemas import (
    DerivedRate,
    IdentityCheck,
    MetricsProfileReport,
    NumericColumnProfile,
    UnitEconomicsSummary,
)

_MISSING_TOKENS = {"", "-", "--", "n/a", "na", "null", "none", "unknown", "nan"}
_IDENTITY_CANDIDATES: dict[str, set[str]] = {
    "video": {"video_id", "videoid", "video id", "item_id", "post_id"},
    "order": {"order_id", "orderid", "order id"},
    "asset": {"asset_id", "assetid", "shot_id", "delivery_id"},
}
# (rate_name, numerator_aliases, denominator_aliases, note)
_DERIVED_RATE_SPECS: tuple[tuple[str, set[str], set[str], str], ...] = (
    (
        "completion_rate",
        {"completed_views", "full_views", "completions"},
        {"views", "video_views", "plays"},
        "completed_views / views (paired non-missing rows)",
    ),
    (
        "product_click_rate",
        {"product_clicks", "clicks", "link_clicks"},
        {"views", "impressions", "reach"},
        "product_clicks / views_or_impressions (paired non-missing rows)",
    ),
    (
        "conversion_rate",
        {"paid_orders", "orders"},
        {"product_clicks", "clicks", "link_clicks"},
        "orders / clicks (paired non-missing rows)",
    ),
    (
        "refund_rate",
        {"refunds", "refund_orders"},
        {"paid_orders", "orders"},
        "refunds / paid_orders (paired non-missing rows)",
    ),
)


def parse_numeric_cell(raw: Any) -> float | None:
    """Parse numeric/currency/percent values while strictly keeping missing values as None."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if math.isfinite(float(raw)) else None

    text = str(raw).strip()
    if text.lower() in _MISSING_TOKENS:
        return None

    cleaned = (
        text.replace(",", "")
        .replace("$", "")
        .replace("￥", "")
        .replace("¥", "")
        .replace("€", "")
        .strip()
    )
    if not cleaned:
        return None
    is_percent = cleaned.endswith("%")
    if is_percent:
        cleaned = cleaned[:-1].strip()
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val / 100.0 if is_percent else val


def load_tabular_file(path: Path) -> tuple[list[str], list[dict[str, Any]]]:
    """Load a CSV (UTF-8-SIG/UTF-8/GB18030) or JSON record list."""
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"数据文件不存在:{resolved}")

    if resolved.suffix.lower() == ".json":
        payload = json.loads(resolved.read_text(encoding="utf-8"))
        rows = payload if isinstance(payload, list) else payload.get("rows", [])
        if not isinstance(rows, list):
            raise ValueError("JSON 数据必须是对象数组或包含 `rows` 数组。")
        headers: list[str] = []
        seen: set[str] = set()
        for row in rows:
            if isinstance(row, dict):
                for key in row:
                    if key not in seen:
                        seen.add(key)
                        headers.append(str(key))
        return headers, [r for r in rows if isinstance(r, dict)]

    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with resolved.open("r", encoding=enc, newline="") as handle:
                reader = csv.DictReader(handle)
                headers = list(reader.fieldnames or [])
                return headers, list(reader)
        except UnicodeDecodeError:
            continue
    raise UnicodeError(f"无法使用 UTF-8 或 GB18030 解码:{resolved}")


def _is_missing_raw(raw: Any) -> bool:
    if raw is None:
        return True
    return str(raw).strip().lower() in _MISSING_TOKENS


def _find_column(headers: list[str], aliases: set[str]) -> str | None:
    lowered = {h.lower().strip(): h for h in headers}
    for alias in aliases:
        if alias in lowered:
            return lowered[alias]
    return None


def compute_unit_economics(
    *,
    total_cost_cents: int,
    accepted_deliveries: int,
    refund_offset_cents: int = 0,
    currency: str = "USD",
) -> UnitEconomicsSummary:
    """Compute qualified-delivery average AI cost (net cost / accepted deliveries)."""
    net = total_cost_cents - refund_offset_cents
    if accepted_deliveries <= 0:
        return UnitEconomicsSummary(
            total_cost_cents=total_cost_cents,
            refund_offset_cents=refund_offset_cents,
            net_cost_cents=net,
            accepted_deliveries=0,
            cost_per_accepted_cents=None,
            currency=currency,
            note="合格交付数为 0,无法计算单条均摊成本(不虚构为 0)。",
        )
    return UnitEconomicsSummary(
        total_cost_cents=total_cost_cents,
        refund_offset_cents=refund_offset_cents,
        net_cost_cents=net,
        accepted_deliveries=accepted_deliveries,
        cost_per_accepted_cents=round(net / accepted_deliveries, 2),
        currency=currency,
        note="net_cost_cents / accepted_deliveries",
    )


def profile_metrics_file(
    input_path: Path,
    *,
    total_cost_cents: int | None = None,
    accepted_deliveries: int | None = None,
    refund_offset_cents: int = 0,
    currency: str = "USD",
) -> MetricsProfileReport:
    """Profile rows, missingness, duplicates, numeric distributions, and explicit derived rates."""
    headers, rows = load_tabular_file(input_path)

    missing_by_column = {h: sum(1 for row in rows if _is_missing_raw(row.get(h))) for h in headers}

    numeric_profile: dict[str, NumericColumnProfile] = {}
    for h in headers:
        parsed = [parse_numeric_cell(row.get(h)) for row in rows]
        valid = [v for v in parsed if v is not None]
        if valid:
            numeric_profile[h] = NumericColumnProfile(
                valid_count=len(valid),
                missing_count=missing_by_column[h],
                min=min(valid),
                max=max(valid),
                mean=round(sum(valid) / len(valid), 6),
                median=round(float(median(valid)), 6),
                sum=round(sum(valid), 6),
            )

    identity_checks: dict[str, IdentityCheck] = {}
    for label, aliases in _IDENTITY_CANDIDATES.items():
        col = _find_column(headers, aliases)
        if not col:
            continue
        nonempty = [str(row.get(col)).strip() for row in rows if not _is_missing_raw(row.get(col))]
        counts = Counter(nonempty)
        dups = [(k, c) for k, c in counts.most_common(10) if c > 1]
        identity_checks[label] = IdentityCheck(
            column=col,
            nonempty_count=len(nonempty),
            unique_count=len(counts),
            duplicate_rows_over_first=sum(c - 1 for c in counts.values() if c > 1),
            top_duplicates=dups,
        )

    derived_rates: list[DerivedRate] = []
    for name, num_aliases, den_aliases, note in _DERIVED_RATE_SPECS:
        num_col = _find_column(headers, num_aliases)
        den_col = _find_column(headers, den_aliases)
        if not num_col or not den_col or num_col == den_col:
            continue
        pairs: list[tuple[float, float]] = []
        for row in rows:
            nv = parse_numeric_cell(row.get(num_col))
            dv = parse_numeric_cell(row.get(den_col))
            if nv is not None and dv is not None:
                pairs.append((nv, dv))
        num_sum = round(sum(p[0] for p in pairs), 6)
        den_sum = round(sum(p[1] for p in pairs), 6)
        rate = round(num_sum / den_sum, 6) if den_sum > 0 else None
        derived_rates.append(
            DerivedRate(
                name=name,
                numerator_column=num_col,
                denominator_column=den_col,
                paired_valid_rows=len(pairs),
                numerator_sum=num_sum,
                denominator_sum=den_sum,
                rate=rate,
                note=note,
            )
        )

    unit_econ = None
    if total_cost_cents is not None and accepted_deliveries is not None:
        unit_econ = compute_unit_economics(
            total_cost_cents=total_cost_cents,
            accepted_deliveries=accepted_deliveries,
            refund_offset_cents=refund_offset_cents,
            currency=currency,
        )

    return MetricsProfileReport(
        generated_at_utc=datetime.now(UTC).isoformat(),
        source=str(input_path.expanduser().resolve()),
        row_count=len(rows),
        columns=headers,
        missing_by_column=missing_by_column,
        numeric_profile=numeric_profile,
        identity_checks=identity_checks,
        derived_rates=derived_rates,
        unit_economics=unit_econ,
        caveats=[
            "仅描述输入文件内可核验的事实,不虚构缺失数据。",
            "缺失值(空串/N/A/null/-)保持缺失,绝不转换为 0。",
            "百分比字符串已归一化为小数比例(例如 12.5% -> 0.125)。",
            "所有比率指标均显式标注分子与分母,且仅基于双列均非缺失的配对行计算。",
            "本统计脚本不输出因果归因结论。",
        ],
    )
