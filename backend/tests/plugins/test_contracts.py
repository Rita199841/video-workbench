"""Tests for shared contracts aligned with video-workbench PR-1, PR-2, PR-5."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.harness.registry import load_skill_manifest
from app.integrations.plugin_contracts import (
    ArtifactId,
    CategorySpec,
    CostReport,
    PackConfig,
    estimate_usd_cents,
    shot_categories,
)


def test_pack_config_loads_dynamic_categories(generic_pack: PackConfig) -> None:
    cats = shot_categories(generic_pack)
    assert [c.code for c in cats] == ["HOOK", "DETAIL", "DEMO", "SCENE", "CTA"]


def test_category_code_rejects_invalid_pattern() -> None:
    with pytest.raises(ValidationError):
        CategorySpec(code="lowercase_bad", name="Bad", description="Invalid code format.")


def test_cost_report_ceiling_cents() -> None:
    # 100k uncached input ($8/1M = $0.80) + 10k output ($40/1M = $0.40) = $1.20 = 120 cents
    assert (
        estimate_usd_cents(
            input_tokens=100_000,
            output_tokens=10_000,
            input_usd_per_1m=8.0,
            output_usd_per_1m=40.0,
        )
        == 120
    )
    # Fractional cent rounds up (never undercounts budget)
    assert (
        estimate_usd_cents(
            input_tokens=100,
            output_tokens=10,
            input_usd_per_1m=8.0,
            output_usd_per_1m=40.0,
        )
        == 1
    )
    # Cached input discounts properly
    cents = estimate_usd_cents(
        input_tokens=100_000,
        cached_input_tokens=80_000,
        output_tokens=0,
        input_usd_per_1m=8.0,
        output_usd_per_1m=40.0,
        cached_input_usd_per_1m=0.40,
    )
    # 20k * $8/1M ($0.16) + 80k * $0.40/1M ($0.032) = $0.192 -> 20 cents
    assert cents == 20


def test_cost_report_strict_fields() -> None:
    report = CostReport(
        provider="openai_astra",
        model="gpt-6.3-astra",
        slot="vision_analyst",
        input_tokens=5000,
        output_tokens=400,
        amount_cents=6,
    )
    assert report.needs_reconciliation is False
    with pytest.raises(ValidationError):
        CostReport(
            provider="openai_astra",
            model="gpt-6.3-astra",
            slot="vision_analyst",
            unknown_field=123,  # type: ignore[call-arg]
        )


def test_manifest_loader_rejects_missing_referenced_file(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        "\n".join(
            [
                "name: broken-skill",
                "version: 1.0.0",
                "description: Missing prompt file test.",
                "track: shared",
                "model_slot: vision_analyst",
                "requires_gate: none",
                "input_schema: schema.json#/input_schema",
                "output_schema: schema.json#/output_schema",
                "prompt_file: SKILL.md",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError):
        load_skill_manifest(manifest)


@pytest.mark.parametrize("identifier", ["../outside", "/tmp/file", "C:\\tmp", "a/b", "a\x00b"])
def test_plugin_ids_cannot_choose_output_paths(identifier):
    with pytest.raises(ValidationError):
        TypeAdapter(ArtifactId).validate_python(identifier)
