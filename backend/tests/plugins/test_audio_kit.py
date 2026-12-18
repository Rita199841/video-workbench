"""Real FFmpeg and unit tests for Batch C: app.integrations.audio_kit & skills/audio-production."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.harness.registry import load_skill_manifest
from app.integrations.audio_kit import (
    DashScopeTTSProvider,
    EdgeTTSProvider,
    MockTTSProvider,
    OpenAITTSProvider,
    VoiceLineInput,
    build_clearance_manifest,
    build_tts_provider,
    format_srt_timestamp,
    generate_ugc_bed,
    mix_voice_with_bed,
    probe_audio,
    run_audio_kit,
)
from app.integrations.audio_kit.cli import main as audio_cli_main
from app.integrations.media_prep.vision_providers import HttpResponse

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("mood", ("lifestyle_warm", "upbeat_clean", "minimal_ambient"))
def test_procedural_ugc_bed_synthesizes_clean_48khz_wav(tmp_path: Path, mood: str) -> None:
    out_a = tmp_path / f"{mood}_a.wav"
    out_b = tmp_path / f"{mood}_b.wav"
    generate_ugc_bed(out_a, duration_ms=2500, mood=mood, seed=42)  # type: ignore[arg-type]
    generate_ugc_bed(out_b, duration_ms=2500, mood=mood, seed=42)  # type: ignore[arg-type]

    assert out_a.read_bytes() == out_b.read_bytes()
    info = probe_audio(out_a)
    assert info.sample_rate == 48000
    assert info.channels == 1
    assert abs(info.duration_ms - 2500) <= 5
    assert info.is_effectively_silent is False


def test_srt_timestamp_formatting() -> None:
    assert format_srt_timestamp(0) == "00:00:00,000"
    assert format_srt_timestamp(65_432) == "00:01:05,432"
    assert format_srt_timestamp(3_661_005) == "01:01:01,005"


def test_end_to_end_audio_kit_with_slot_fitting_ducking_and_clearance(tmp_path: Path) -> None:
    out_dir = tmp_path / "audio_run"
    lines = [
        # Short text padded to exact 1500ms slot
        VoiceLineInput(line_id="S01", text="Quick look right here.", target_duration_ms=1500),
        # Free-flow natural line
        VoiceLineInput(line_id="S02", text="Notice how smooth and clean this works every day."),
        # Very long text constrained to short 1000ms slot -> clamped at 1.25x & flagged review
        VoiceLineInput(
            line_id="S03",
            text=(
                "This line is intentionally much longer than one second so that safe tempo "
                "clamping triggers a human review flag instead of sounding distorted."
            ),
            target_duration_ms=1000,
        ),
    ]
    result = run_audio_kit(
        lines,
        out_dir,
        provider=MockTTSProvider(ms_per_char=60.0),
        voice="alloy",
        include_bed=True,
        bed_mood="upbeat_clean",
        ducking_enabled=True,
    )

    assert Path(result.voice_master_path).is_file()
    assert Path(result.srt_path).is_file()
    assert Path(result.timing_json_path).is_file()
    assert result.bed_path and Path(result.bed_path).is_file()
    assert result.mixed_master_path and Path(result.mixed_master_path).is_file()
    assert (out_dir / "audio_clearance.json").is_file()
    assert (out_dir / "audio_kit_report.json").is_file()

    # Slot fitting assertions
    assert result.lines[0].segment_duration_ms == 1500
    assert result.lines[0].needs_human_review is False
    assert result.lines[2].applied_tempo == 1.25
    assert result.lines[2].needs_human_review is True
    assert result.lines[2].review_note is not None

    # Mixed master preserves 48kHz stereo, non-silent, and aligns duration with voice master
    assert result.mixed_probe is not None
    assert result.mixed_probe.sample_rate == 48000
    assert result.mixed_probe.channels == 2
    assert result.mixed_probe.is_effectively_silent is False
    assert abs(result.mixed_probe.duration_ms - result.voice_probe.duration_ms) <= 2

    # Commercial & cross-platform clearance green for commercial TTS + procedural bed
    assert result.clearance.voice_master_preserved is True
    assert result.clearance.all_layers_commercial_cleared is True
    assert result.clearance.cross_platform_ready is True
    assert result.cost_report is not None and result.cost_report.amount_cents == 0

    srt_content = Path(result.srt_path).read_text(encoding="utf-8")
    assert "00:00:00,000 -->" in srt_content
    assert "Quick look right here." in srt_content


def test_mixer_loops_short_bed_and_supports_no_ducking(tmp_path: Path) -> None:
    voice = tmp_path / "voice.wav"
    bed = tmp_path / "short_bed.wav"
    mixed = tmp_path / "mixed.wav"
    MockTTSProvider(ms_per_char=80.0).synthesize(
        "A longer spoken line that exceeds a one second background loop cleanly.",
        voice,
        voice="alloy",
    )
    generate_ugc_bed(bed, duration_ms=1000, mood="minimal_ambient")

    mixed_probe = mix_voice_with_bed(voice, bed, mixed, music_volume=0.12, ducking_enabled=False)
    voice_probe = probe_audio(voice)
    assert abs(mixed_probe.duration_ms - voice_probe.duration_ms) <= 30
    assert mixed_probe.is_effectively_silent is False


def test_commercial_tts_providers_payload_and_cost(tmp_path: Path) -> None:
    sample_wav = tmp_path / "sample.wav"
    MockTTSProvider().synthesize("hello", sample_wav, voice="alloy")
    wav_bytes = sample_wav.read_bytes()

    def fake_transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        assert method == "POST"
        assert url.endswith("/audio/speech")
        payload = json.loads((body or b"{}").decode("utf-8"))
        assert payload["response_format"] == "wav"
        return HttpResponse(200, wav_bytes, headers={"x-request-id": "req_tts_01"})

    oai = OpenAITTSProvider(api_key="sk-test", model="gpt-4o-mini-tts", transport=fake_transport)
    out_oai = tmp_path / "oai.wav"
    u1 = oai.synthesize("Hello world from workbench.", out_oai, voice="coral", speed=1.05)
    assert out_oai.is_file()
    assert u1.amount_cents == 1
    assert u1.request_id == "req_tts_01"
    assert oai.rights_tier == "licensed_commercial_tts"

    ds = DashScopeTTSProvider(api_key="ds-test", transport=fake_transport)
    out_ds = tmp_path / "ds.wav"
    u2 = ds.synthesize("欢迎使用通用视频工作台音频工具箱。", out_ds, voice="longxiaochun")
    assert out_ds.is_file()
    assert u2.amount_cents == 1

    assert EdgeTTSProvider().rights_tier == "preview_only_non_commercial"
    assert build_tts_provider("mock") is not None
    with pytest.raises(ValueError, match="不支持的 TTS provider"):
        build_tts_provider("bad_tts")


def test_clearance_manifest_enforces_cml_and_preview_rules() -> None:
    cml = build_clearance_manifest(
        voice_source_label="openai_tts:gpt-4o-mini-tts:alloy",
        voice_rights_tier="licensed_commercial_tts",
        bed_source_label="tiktok_cml:track_999",
        bed_rights_tier="cml_platform_only",
        voice_master_preserved=True,
    )
    assert cml.all_layers_commercial_cleared is True
    assert cml.cross_platform_ready is False
    assert any("voice_master.wav" in note for note in cml.action_required)

    draft = build_clearance_manifest(
        voice_source_label="edge_tts:preview",
        voice_rights_tier="preview_only_non_commercial",
        bed_source_label="procedural:lifestyle_warm",
        bed_rights_tier="procedural_original",
    )
    assert draft.all_layers_commercial_cleared is False
    assert draft.cross_platform_ready is False


def test_audio_production_skill_manifest_and_cli_smoke(tmp_path: Path, capsys) -> None:
    skill_dir = REPO_ROOT / "skills" / "audio-production"
    manifest = load_skill_manifest(skill_dir / "manifest.yaml")
    assert manifest.name == "audio-production"
    assert manifest.model_slot == "creative_copy"
    assert manifest.track == "shared"

    schema_doc = json.loads((skill_dir / "schema.json").read_text("utf-8"))
    out_schema = schema_doc["output_schema"]
    assert out_schema["additionalProperties"] is False
    assert set(out_schema["required"]) == set(out_schema["properties"].keys())

    bed_out = tmp_path / "cli_bed.wav"
    assert audio_cli_main(["bed", "--out", str(bed_out), "--duration-ms", "1500"]) == 0
    assert bed_out.is_file()
    capsys.readouterr()

    script_file = tmp_path / "script.json"
    script_file.write_text(
        json.dumps({"lines": [{"text": "First line."}, {"text": "Second line."}]}),
        encoding="utf-8",
    )
    run_out = tmp_path / "cli_run"
    assert (
        audio_cli_main(
            [
                "run",
                "--script",
                str(script_file),
                "--out-dir",
                str(run_out),
                "--provider",
                "mock",
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["commercial_cleared"] is True
    assert summary["cost_cents"] == 0
