"""Unit and integration tests for Batch D (Part 2): analytics & skills/content-analytics."""

from __future__ import annotations

import json
from pathlib import Path

from app.harness.registry import load_skill_manifest
from app.integrations.analytics import (
    compute_unit_economics,
    parse_numeric_cell,
    profile_metrics_file,
)
from app.integrations.analytics.cli import main as analytics_cli_main

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_parse_numeric_cell_preserves_missing_vs_zero() -> None:
    assert parse_numeric_cell("0") == 0.0
    assert parse_numeric_cell("$1,250.50") == 1250.5
    assert parse_numeric_cell("￥88.2") == 88.2
    assert parse_numeric_cell("12.5%") == 0.125
    assert parse_numeric_cell("") is None
    assert parse_numeric_cell("N/A") is None
    assert parse_numeric_cell("-") is None
    assert parse_numeric_cell(None) is None


def test_profile_metrics_csv_with_missing_duplicates_and_derived_rates(tmp_path: Path) -> None:
    csv_file = tmp_path / "perf.csv"
    csv_file.write_text(
        "\n".join(
            [
                "video_id,views,completed_views,product_clicks,paid_orders,gmv,ctr_reported",
                "V001,1000,250,50,5,$120.00,5.0%",
                "V002,2000,400,100,10,$240.00,5.0%",
                "V001,0,0,0,0,$0,0%",
                "V003,500,N/A,-,N/A,N/A,",
            ]
        )
        + "\n",
        encoding="utf-8-sig",
    )

    report = profile_metrics_file(
        csv_file,
        total_cost_cents=1250,
        accepted_deliveries=5,
        refund_offset_cents=250,
    )
    assert report.row_count == 4
    # Missing values never converted to 0: V003 missing completed_views -> valid_count=3, missing=1
    assert report.numeric_profile["completed_views"].valid_count == 3
    assert report.numeric_profile["completed_views"].missing_count == 1
    assert report.numeric_profile["views"].min == 0.0
    assert report.numeric_profile["ctr_reported"].mean == round((0.05 + 0.05 + 0.0) / 3, 6)

    # Duplicate video_id V001 flagged cleanly
    assert report.identity_checks["video"].unique_count == 3
    assert report.identity_checks["video"].duplicate_rows_over_first == 1
    assert report.identity_checks["video"].top_duplicates == [("V001", 2)]

    # Derived rates computed strictly on paired non-missing rows
    rates = {r.name: r for r in report.derived_rates}
    assert rates["completion_rate"].paired_valid_rows == 3
    assert rates["completion_rate"].rate == round(650 / 3000, 6)
    assert rates["conversion_rate"].paired_valid_rows == 3
    assert rates["conversion_rate"].rate == round(15 / 150, 6)

    # Unit economics: (1250 - 250) / 5 = 200.0 cents
    assert report.unit_economics is not None
    assert report.unit_economics.net_cost_cents == 1000
    assert report.unit_economics.cost_per_accepted_cents == 200.0


def test_profile_metrics_supports_gb18030_and_json_and_zero_deliveries(tmp_path: Path) -> None:
    gb_csv = tmp_path / "cn_gb.csv"
    gb_csv.write_bytes("视频ID,views,orders\nA1,100,2\nA2,200,3\n".encode("gb18030"))
    rep_gb = profile_metrics_file(gb_csv)
    assert rep_gb.row_count == 2
    assert rep_gb.numeric_profile["views"].sum == 300.0

    json_file = tmp_path / "rows.json"
    json_file.write_text(
        json.dumps([{"video_id": "X1", "views": 400}, {"video_id": "X2", "views": None}]),
        encoding="utf-8",
    )
    rep_json = profile_metrics_file(json_file)
    assert rep_json.numeric_profile["views"].valid_count == 1
    assert rep_json.missing_by_column["views"] == 1

    zero_econ = compute_unit_economics(total_cost_cents=500, accepted_deliveries=0)
    assert zero_econ.cost_per_accepted_cents is None


def test_content_analytics_skill_manifest_and_cli_smoke(tmp_path: Path, capsys) -> None:
    skill_dir = REPO_ROOT / "skills" / "content-analytics"
    manifest = load_skill_manifest(skill_dir / "manifest.yaml")
    assert manifest.name == "content-analytics"
    assert manifest.model_slot == "orchestrator"
    assert manifest.requires_gate == "none"
    assert "references/ab-test-guardrails.md" in manifest.references
    assert (REPO_ROOT / "docs" / "harness" / "orchestrator-principles.md").is_file()
    assert (REPO_ROOT / "docs" / "harness" / "trend-validation-gate.md").is_file()

    schema_doc = json.loads((skill_dir / "schema.json").read_text("utf-8"))
    out_schema = schema_doc["output_schema"]
    assert out_schema["additionalProperties"] is False
    assert set(out_schema["required"]) == set(out_schema["properties"].keys())

    csv_file = tmp_path / "mini.csv"
    csv_file.write_text("video_id,views,orders\nV1,500,4\n", encoding="utf-8")
    out_json = tmp_path / "profile.json"
    assert (
        analytics_cli_main(
            [
                "profile",
                str(csv_file),
                "--out",
                str(out_json),
                "--total-cost-cents",
                "400",
                "--accepted-deliveries",
                "2",
            ]
        )
        == 0
    )
    assert out_json.is_file()
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["unit_economics"]["cost_per_accepted_cents"] == 200.0
