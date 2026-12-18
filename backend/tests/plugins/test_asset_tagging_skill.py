"""Skill manifest, end-to-end media_prep pipeline, CLI, and zero-hardcoding verification."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from app.harness.registry import load_skill_manifest
from app.integrations.media_prep.cli import main as cli_main
from app.integrations.media_prep.pipeline import run_media_prep
from app.integrations.media_prep.vision_providers import MockVisionProvider
from app.integrations.plugin_contracts import PackConfig

REPO_ROOT = Path(__file__).resolve().parents[3]
FORBIDDEN_DOMAIN_TERMS = ("huloo", "playmat", "台灯", "地垫")


def test_asset_tagging_manifest_and_strict_schema() -> None:
    skill_dir = REPO_ROOT / "skills" / "asset-tagging"
    manifest = load_skill_manifest(skill_dir / "manifest.yaml")

    assert manifest.name == "asset-tagging"
    assert manifest.model_slot == "vision_analyst"
    assert manifest.track == "shared"
    assert manifest.requires_gate == "none"

    schema_doc = json.loads((skill_dir / "schema.json").read_text("utf-8"))
    out_schema = schema_doc["output_schema"]
    assert out_schema["additionalProperties"] is False
    shot_item = out_schema["properties"]["shots"]["items"]
    assert shot_item["additionalProperties"] is False
    assert set(shot_item["required"]) == set(shot_item["properties"].keys())


def test_end_to_end_pipeline_with_real_ffmpeg_and_mock_vision(
    multi_scene_video: Path, generic_pack: PackConfig, tmp_path: Path
) -> None:
    out_dir = tmp_path / "run_out"
    result = run_media_prep(
        multi_scene_video,
        out_dir,
        pack_config=generic_pack,
        provider=MockVisionProvider(),
        do_slice=True,
    )

    assert len(result.shots) == 4
    assert len(result.tags) == 4
    assert len(result.inventory_draft) == 4
    assert result.proxy is not None and result.proxy.within_astra_limit is True
    assert result.proxy.contact_sheet_path and Path(result.proxy.contact_sheet_path).is_file()
    assert result.cost_report is not None and result.cost_report.amount_cents == 0

    usable_drafts = [d for d in result.inventory_draft if d.usable]
    assert len(usable_drafts) == 3
    assert all(d.sliced_path and Path(d.sliced_path).is_file() for d in usable_drafts)
    assert (out_dir / "media_prep_report.json").is_file()
    assert (out_dir / "workbench_inventory_draft.json").is_file()


def test_cli_smoke_execution(multi_scene_video: Path, tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "cli_out"
    exit_code = cli_main(
        [
            "run",
            "--video",
            str(multi_scene_video),
            "--out-dir",
            str(out_dir),
            "--pack-json",
            str(Path(__file__).with_name("example-generic-pack.json")),
            "--provider",
            "mock",
        ]
    )
    assert exit_code == 0
    stdout = json.loads(capsys.readouterr().out)
    assert stdout["shots"] == 4
    assert stdout["tagged"] == 4
    assert stdout["cost_cents"] == 0


def test_zero_hardcoded_brand_or_industry_terms() -> None:
    roots = (
        REPO_ROOT / "skills",
        REPO_ROOT / "backend" / "app",
        REPO_ROOT / "docs" / "harness",
        REPO_ROOT / "apps" / "web" / "src",
        REPO_ROOT / "contracts",
    )
    hits: list[str] = []
    for root in roots:
        for path in root.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            content = path.read_text(encoding="utf-8", errors="ignore").lower()
            for term in FORBIDDEN_DOMAIN_TERMS:
                if term in content:
                    hits.append(f"{path.relative_to(REPO_ROOT)} contains `{term}`")
    assert hits == []


def test_plugin_runtime_avoids_heavy_dependencies():
    root = REPO_ROOT / "backend" / "app" / "integrations"
    forbidden = {"cv2", "torch", "torchvision", "clip", "numpy", "PIL"}
    for package in ("media_prep", "audio_kit", "analytics", "image_gen"):
        for path in (root / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    modules = [entry.name for entry in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                else:
                    continue
                assert not forbidden.intersection(m.split(".")[0] for m in modules), path
