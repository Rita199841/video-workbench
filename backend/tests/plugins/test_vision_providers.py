"""Unit tests for vision_analyst providers (GPT-6.3 Astra, Gemini, OpenAI-compat, Mock)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.integrations.media_prep.proxy import ASTRA_MAX_BYTES
from app.integrations.media_prep.schemas import ShotCandidate, VideoProbe
from app.integrations.media_prep.vision_providers import (
    GeminiVisionProvider,
    HttpResponse,
    OpenAIAstraProvider,
    OpenAICompatibleVisionProvider,
    VisionProviderError,
    VisionTagRequest,
    build_vision_provider,
)
from app.integrations.plugin_contracts import PackConfig, shot_categories

REPO_ROOT = Path(__file__).resolve().parents[3]


def _sample_request(
    tmp_path: Path, generic_pack: PackConfig, *, include_black: bool = True
) -> VisionTagRequest:
    proxy_file = tmp_path / "proxy.mp4"
    proxy_file.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    thumb_a = tmp_path / "S01.jpg"
    thumb_a.write_bytes(b"\xff\xd8\xff\xe0FAKEJPEG")
    thumb_b = tmp_path / "S02.jpg"
    thumb_b.write_bytes(b"\xff\xd8\xff\xe0FAKEJPEG")

    probe = VideoProbe(
        source_path=str(proxy_file),
        size_bytes=proxy_file.stat().st_size,
        sha256="a" * 64,
        width=1080,
        height=1920,
        fps=30.0,
        duration_ms=4000,
        video_codec="h264",
        has_audio=True,
        audio_codec="aac",
        audio_sample_rate=48000,
    )
    shots = [
        ShotCandidate(
            shot_id="SRC-S01",
            shot_index=1,
            start_ms=0,
            end_ms=1500,
            duration_ms=1500,
            thumbnail_path=str(thumb_a),
        ),
        ShotCandidate(
            shot_id="SRC-S02",
            shot_index=2,
            start_ms=1500,
            end_ms=2800,
            duration_ms=1300,
            thumbnail_path=str(thumb_b),
        ),
    ]
    if include_black:
        shots.append(
            ShotCandidate(
                shot_id="SRC-S03",
                shot_index=3,
                start_ms=2800,
                end_ms=4000,
                duration_ms=1200,
                is_black_filtered=True,
                black_ratio=0.95,
            )
        )

    schema_doc = json.loads(
        (REPO_ROOT / "skills" / "asset-tagging" / "schema.json").read_text("utf-8")
    )
    prompt = (REPO_ROOT / "skills" / "asset-tagging" / "SKILL.md").read_text("utf-8")
    return VisionTagRequest(
        source_probe=probe,
        proxy_path=proxy_file,
        shots=shots,
        categories=shot_categories(generic_pack),
        pack_config=generic_pack,
        skill_prompt=prompt,
        output_schema=schema_doc["output_schema"],
        min_confidence=0.65,
    )


def test_openai_astra_uses_video_read_cleans_file_and_computes_exact_cost(
    tmp_path: Path, generic_pack: PackConfig
) -> None:
    calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def fake_transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        calls.append((method, url, headers, body))
        if method == "POST" and url.endswith("/files"):
            assert body is not None and not isinstance(body, bytes)
            encoded = b"".join(body)
            assert len(encoded) == int(headers["Content-Length"])
            assert b'filename="preview.mp4"' in encoded
            return HttpResponse(200, json.dumps({"id": "file_test_123"}).encode())
        if method == "POST" and url.endswith("/responses"):
            payload = json.loads((body or b"{}").decode("utf-8"))
            assert payload["model"] == "gpt-6.3-astra"
            assert payload["tools"] == [{"type": "video_read"}]
            assert payload["text"]["format"]["strict"] is True
            # Verify black-filtered SRC-S03 was NOT sent to waste tokens
            input_text = payload["input"][0]["content"][1]["text"]
            assert "SRC-S01" in input_text and "SRC-S02" in input_text
            assert "SRC-S03" not in input_text
            resp_obj: dict[str, Any] = {
                "id": "resp_astra_001",
                "output_text": json.dumps(
                    {
                        "shots": [
                            {
                                "shot_id": "SRC-S01",
                                "category_code": "HOOK",
                                "secondary_categories": ["DEMO"],
                                "confidence": 0.92,
                                "visual_summary": "Fast reveal with upbeat audio cue.",
                                "audio_cue": "energetic voice opening",
                                "quality_score": 0.95,
                                "usable": True,
                                "reject_reason": None,
                                "recommended_role": "钩子",
                                "needs_human_review": False,
                            },
                            {
                                "shot_id": "SRC-S02",
                                "category_code": "HALLUCINATED_CODE",
                                "secondary_categories": [],
                                "confidence": 0.50,
                                "visual_summary": "Ambiguous shot.",
                                "audio_cue": "",
                                "quality_score": 0.6,
                                "usable": True,
                                "reject_reason": None,
                                "recommended_role": "使用",
                                "needs_human_review": False,
                            },
                        ]
                    }
                ),
                "usage": {
                    "input_tokens": 50_000,
                    "output_tokens": 1_000,
                    "input_tokens_details": {"cached_tokens": 10_000},
                },
            }
            return HttpResponse(200, json.dumps(resp_obj).encode())
        if method == "DELETE" and url.endswith("/files/file_test_123"):
            return HttpResponse(200, b'{"deleted": true}')
        raise AssertionError(f"Unexpected call: {method} {url}")

    provider = OpenAIAstraProvider(api_key="sk-test", transport=fake_transport)
    tags, cost = provider.tag_shots(_sample_request(tmp_path, generic_pack))

    # Upload -> Responses -> Delete cleanup
    assert [(m, u.split("/v1")[1]) for m, u, _, _ in calls] == [
        ("POST", "/files"),
        ("POST", "/responses"),
        ("DELETE", "/files/file_test_123"),
    ]
    assert len(tags) == 3
    assert tags[0].category_code == "HOOK"
    assert tags[0].needs_human_review is False
    # Hallucinated category coerced to UNKNOWN and flagged for review
    assert tags[1].category_code == "UNKNOWN"
    assert tags[1].needs_human_review is True
    # Black shot deterministically rejected without calling API
    assert tags[2].usable is False
    assert tags[2].reject_reason == "black_frame_filtered"

    # 40k*$8/1M ($0.32) + 10k*$0.40/1M ($0.004) + 1k*$40/1M ($0.04) = $0.364 -> 37 cents
    assert cost.amount_cents == 37
    assert cost.needs_reconciliation is False
    assert cost.request_id == "resp_astra_001"


def test_openai_astra_rejects_oversized_proxy_before_upload(
    tmp_path: Path, generic_pack: PackConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    req = _sample_request(tmp_path, generic_pack, include_black=False)
    real_stat = Path.stat

    class FakeStat:
        st_size = ASTRA_MAX_BYTES + 1

    monkeypatch.setattr(
        Path,
        "stat",
        lambda self, *a, **kw: FakeStat() if self == req.proxy_path else real_stat(self, *a, **kw),
    )

    called = False

    def fail_transport(*args: Any, **kwargs: Any) -> HttpResponse:
        nonlocal called
        called = True
        return HttpResponse(200, b"{}")

    provider = OpenAIAstraProvider(api_key="sk-test", transport=fail_transport)
    with pytest.raises(VisionProviderError, match="512 MiB"):
        provider.tag_shots(req)
    assert called is False


def test_openai_compat_and_gemini_keyframe_providers(
    tmp_path: Path, generic_pack: PackConfig
) -> None:
    req = _sample_request(tmp_path, generic_pack, include_black=False)
    sample_json = json.dumps(
        {
            "shots": [
                {
                    "shot_id": "SRC-S01",
                    "category_code": "DETAIL",
                    "secondary_categories": [],
                    "confidence": 0.85,
                    "visual_summary": "Close-up texture view.",
                    "audio_cue": "",
                    "quality_score": 0.88,
                    "usable": True,
                    "reject_reason": None,
                    "recommended_role": "背书",
                    "needs_human_review": False,
                }
            ]
        }
    )

    def compat_transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        assert url.endswith("/chat/completions")
        return HttpResponse(
            200,
            json.dumps(
                {
                    "id": "chatcmpl_1",
                    "choices": [{"message": {"content": sample_json}}],
                    "usage": {"prompt_tokens": 1200, "completion_tokens": 200},
                }
            ).encode(),
        )

    compat = OpenAICompatibleVisionProvider(api_key="test-key", transport=compat_transport)
    tags, cost = compat.tag_shots(req)
    assert tags[0].category_code == "DETAIL"
    # SRC-S02 omitted by provider -> fallback tag with needs_human_review=True
    assert tags[1].category_code == "UNKNOWN"
    assert tags[1].reject_reason == "missing_model_output"
    assert tags[1].needs_human_review is True
    assert cost.amount_cents is not None and cost.amount_cents >= 1

    def gemini_transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        assert ":generateContent" in url
        assert headers["x-goog-api-key"] == "gem-key"
        return HttpResponse(
            200,
            json.dumps(
                {
                    "candidates": [{"content": {"parts": [{"text": sample_json}]}}],
                    "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 150},
                }
            ).encode(),
        )

    gemini = GeminiVisionProvider(api_key="gem-key", transport=gemini_transport)
    g_tags, g_cost = gemini.tag_shots(req)
    assert g_tags[0].category_code == "DETAIL"
    assert g_cost.provider == "gemini"
    assert g_cost.amount_cents is not None and g_cost.amount_cents >= 1


def test_build_vision_provider_factory() -> None:
    assert build_vision_provider("mock") is not None
    with pytest.raises(ValueError, match="不支持的 vision provider"):
        build_vision_provider("unknown_provider")


def test_astra_distinguishes_missing_counters_from_explicit_zero():
    provider = OpenAIAstraProvider(api_key="test")
    for usage in (None, {}, {"input_tokens": 0}):
        receipt = provider._compute_cost({"usage": usage})
        assert receipt.needs_reconciliation and receipt.amount_cents is None
    receipt = provider._compute_cost({"usage": {"input_tokens": 0, "output_tokens": 0}})
    assert not receipt.needs_reconciliation and receipt.amount_cents == 0
