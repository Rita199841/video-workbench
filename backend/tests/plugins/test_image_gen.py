"""Unit and integration tests for Batch D (Part 1): image_gen & skills/ugc-image-text."""

from __future__ import annotations

import base64
import csv
import json
import zipfile
from pathlib import Path

import pytest

from app.harness.registry import load_skill_manifest
from app.integrations.image_gen import (
    DashScopeImageProvider,
    ImageGenRequest,
    ImageProviderError,
    ImageTextPackage,
    MockImageProvider,
    OpenAIImageProvider,
    build_image_provider,
    export_draftpilot_bundle,
    make_solid_png,
    review_image_text_package,
    safe_csv_cell,
)
from app.integrations.image_gen.cli import main as image_cli_main
from app.integrations.media_prep.vision_providers import HttpResponse
from app.integrations.plugin_contracts import PackConfig

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_dashscope_and_openai_image_providers(tmp_path: Path) -> None:
    png = make_solid_png(16, 24, (120, 180, 200))
    ref_img = tmp_path / "ref.png"
    ref_img.write_bytes(png)
    b64_png = base64.b64encode(png).decode("ascii")

    def fake_transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        if method == "POST" and url.endswith("/images/generations"):
            payload = json.loads((body or b"{}").decode("utf-8"))
            if "dashscope" in url:
                assert payload["image"].startswith("data:image/png;base64,")
                assert payload["watermark"] is False
            return HttpResponse(
                200,
                json.dumps({"data": [{"b64_json": b64_png}]}).encode(),
                headers={"x-request-id": "req_img_01"},
            )
        raise AssertionError(f"Unexpected call: {method} {url}")

    ds = DashScopeImageProvider(api_key="ds-key", transport=fake_transport)
    art1 = ds.generate(
        ImageGenRequest(prompt="Natural daylight desk setup", reference_paths=[str(ref_img)]),
        tmp_path / "out_ds.png",
    )
    assert Path(art1.output_path).is_file()
    assert art1.cost_report.amount_cents == 3
    assert art1.request_id == "req_img_01"

    oai = OpenAIImageProvider(api_key="sk-key", transport=fake_transport)
    art2 = oai.generate(
        ImageGenRequest(prompt="Minimalist lifestyle shot"),
        tmp_path / "out_oai.png",
    )
    assert Path(art2.output_path).is_file()
    assert art2.cost_report.amount_cents == 8

    # Invalid non-image response must fail loudly
    def bad_transport(*args, **kwargs) -> HttpResponse:
        bad = base64.b64encode(b"NOT_AN_IMAGE").decode("ascii")
        return HttpResponse(200, json.dumps({"data": [{"b64_json": bad}]}).encode())

    bad_oai = OpenAIImageProvider(api_key="sk-key", transport=bad_transport)
    with pytest.raises(ImageProviderError, match="PNG 或 JPEG"):
        bad_oai.generate(ImageGenRequest(prompt="test"), tmp_path / "bad.png")

    assert build_image_provider("mock") is not None
    with pytest.raises(ValueError, match="不支持的 image provider"):
        build_image_provider("unknown_img")


def test_universal_review_gate_and_draftpilot_export(tmp_path: Path) -> None:
    mock = MockImageProvider()
    img1 = mock.generate(ImageGenRequest(prompt="frame 1"), tmp_path / "f1.png").output_path
    img2 = mock.generate(ImageGenRequest(prompt="frame 2"), tmp_path / "f2.png").output_path

    # Normal descriptive specs (e.g. "12 inch waterproof nonslip") must PASS (no SKU hard-block)
    ok_pkg = ImageTextPackage(
        package_id="POST-001",
        image_files=[img1, img2],
        caption="=Compact 12 inch waterproof nonslip organizer in everyday home routine.",
        hashtags=["#homeorganization", "everydaysetup", "ugcstyle"],
        commercial_relationship="owned",
        commercial_disclosure=True,
        ai_generated=True,
        ai_disclosure=True,
        rights_pass=True,
        notes="batch-1",
    )
    report = review_image_text_package(ok_pkg, pack_config=PackConfig(banned_words=["miracle"]))
    assert report.status == "PASS"
    assert report.image_count == 2
    assert report.media_sha256 is not None

    # Export DraftPilot bundle and verify 4-column CSV + formula escaping + ZIP contents
    with pytest.raises(ValueError, match="Duplicate"):
        export_draftpilot_bundle([ok_pkg, ok_pkg], tmp_path / "duplicates")
    assert safe_csv_cell("  =1+1").startswith("'")
    bundle = export_draftpilot_bundle([ok_pkg], tmp_path / "dp_out")
    assert bundle.bundle_count == 1
    csv_path = Path(bundle.csv_path)
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["视频路径", "标题", "标签", "备注"]
    assert rows[1][1].startswith("'=")  # formula injection escaped
    assert "#homeorganization #everydaysetup #ugcstyle" == rows[1][2]

    zip_file = Path(rows[1][0])
    assert zip_file.is_file()
    with zipfile.ZipFile(zip_file, "r") as zf:
        assert zf.namelist() == ["01_f1.png", "02_f2.png"]

    # Missing AIGC disclosure or hitting custom pack banned word -> HOLD (blocked from export)
    hold_pkg = ok_pkg.model_copy(update={"ai_disclosure": False, "caption": "A miracle gadget"})
    hold_rep = review_image_text_package(hold_pkg, pack_config=PackConfig(banned_words=["miracle"]))
    assert hold_rep.status == "HOLD"
    assert "miracle" in hold_rep.banned_words_hit
    with pytest.raises(ValueError, match="HOLD"):
        export_draftpilot_bundle([hold_pkg], tmp_path / "dp_blocked")

    # Fake social proof -> REJECT
    rej_pkg = ok_pkg.model_copy(update={"fake_social_proof": True})
    assert review_image_text_package(rej_pkg).status == "REJECT"
    assert safe_csv_cell("+123") == "'+123"


def test_ugc_image_text_skill_manifest_and_cli_smoke(tmp_path: Path, capsys) -> None:
    skill_dir = REPO_ROOT / "skills" / "ugc-image-text"
    manifest = load_skill_manifest(skill_dir / "manifest.yaml")
    assert manifest.name == "ugc-image-text"
    assert manifest.model_slot == "creative_copy"
    assert manifest.requires_gate == "G3"

    schema_doc = json.loads((skill_dir / "schema.json").read_text("utf-8"))
    out_schema = schema_doc["output_schema"]
    assert out_schema["additionalProperties"] is False
    assert set(out_schema["required"]) == set(out_schema["properties"].keys())

    img_out = tmp_path / "cli_gen.png"
    assert image_cli_main(["generate", "--prompt", "candid desk", "--out", str(img_out)]) == 0
    assert img_out.is_file()
    capsys.readouterr()

    pkg_file = tmp_path / "pkg.json"
    pkg_file.write_text(
        json.dumps(
            {
                "package_id": "CLI-01",
                "image_files": [str(img_out)],
                "caption": "Simple lifestyle check.",
                "hashtags": ["daily", "setup", "minimal"],
            }
        ),
        encoding="utf-8",
    )
    assert image_cli_main(["review", "--package", str(pkg_file)]) == 0
    capsys.readouterr()

    pkgs_file = tmp_path / "pkgs.json"
    pkgs_file.write_text(json.dumps([json.loads(pkg_file.read_text("utf-8"))]), encoding="utf-8")
    assert (
        image_cli_main(["pack", "--packages", str(pkgs_file), "--out-dir", str(tmp_path / "out")])
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["bundle_count"] == 1
