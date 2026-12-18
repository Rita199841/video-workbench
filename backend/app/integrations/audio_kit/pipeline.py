"""End-to-end Batch C pipeline: timed TTS + zero-copyright bed + sidechain ducking + clearance."""

from __future__ import annotations

from pathlib import Path

from .bed_synth import generate_ugc_bed
from .clearance import build_clearance_manifest
from .mixer import mix_voice_with_bed
from .schemas import AudioKitResult, AudioRightsTier, BedMood, VoiceLineInput
from .tts_providers import TTSProvider
from .voiceover import synthesize_timed_voiceover


def run_audio_kit(
    lines: list[VoiceLineInput],
    out_dir: Path,
    *,
    provider: TTSProvider,
    voice: str = "alloy",
    default_gap_ms: int = 180,
    include_bed: bool = True,
    bed_mood: BedMood = "lifestyle_warm",
    bed_seed: int = 24,
    custom_bed_path: Path | None = None,
    custom_bed_rights: AudioRightsTier = "unknown_hold",
    music_volume: float = 0.14,
    ducking_enabled: bool = True,
    target_lufs: float = -16.0,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> AudioKitResult:
    """Produce music-free voice_master.wav, SRT, optional procedural bed, mixed master, & rights."""
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    voice_wav = out_dir / "voice_master.wav"
    timing_json = out_dir / "timing.json"
    srt_path = out_dir / "subtitles.srt"

    timed_lines, voice_probe, cost_report = synthesize_timed_voiceover(
        lines,
        provider=provider,
        out_voice_wav=voice_wav,
        out_timing_json=timing_json,
        out_srt=srt_path,
        voice=voice,
        default_gap_ms=default_gap_ms,
        ffmpeg_bin=ffmpeg_bin,
        ffprobe_bin=ffprobe_bin,
    )

    warnings: list[str] = []
    for line in timed_lines:
        if line.needs_human_review and line.review_note:
            warnings.append(f"{line.line_id}: {line.review_note}")

    bed_path: Path | None = None
    mixed_path: Path | None = None
    mixed_probe = None
    bed_label: str | None = None
    bed_rights: AudioRightsTier | None = None

    if custom_bed_path is not None:
        bed_path = custom_bed_path.expanduser().resolve()
        bed_label = f"custom:{bed_path.name}"
        bed_rights = custom_bed_rights
    elif include_bed:
        bed_path = out_dir / f"bed_{bed_mood}_s{bed_seed}.wav"
        generate_ugc_bed(
            bed_path,
            duration_ms=voice_probe.duration_ms + 500,
            mood=bed_mood,
            seed=bed_seed,
        )
        bed_label = f"procedural:{bed_mood}:seed={bed_seed}"
        bed_rights = "procedural_original"

    if bed_path is not None:
        mixed_path = out_dir / "mixed_master.wav"
        mixed_probe = mix_voice_with_bed(
            voice_wav,
            bed_path,
            mixed_path,
            music_volume=music_volume,
            ducking_enabled=ducking_enabled,
            target_lufs=target_lufs,
            ffmpeg_bin=ffmpeg_bin,
            ffprobe_bin=ffprobe_bin,
        )

    clearance = build_clearance_manifest(
        voice_source_label=f"{provider.provider_name}:{provider.model_name}:{voice}",
        voice_rights_tier=provider.rights_tier,
        bed_source_label=bed_label,
        bed_rights_tier=bed_rights,
        voice_master_preserved=voice_wav.is_file(),
    )
    if not clearance.all_layers_commercial_cleared:
        warnings.append("存在未获商用授权的音轨层,发布前请核对 audio_clearance.json。")

    result = AudioKitResult(
        voice_master_path=str(voice_wav.resolve()),
        srt_path=str(srt_path.resolve()),
        timing_json_path=str(timing_json.resolve()),
        bed_path=str(bed_path.resolve()) if bed_path else None,
        mixed_master_path=str(mixed_path.resolve()) if mixed_path else None,
        voice_probe=voice_probe,
        mixed_probe=mixed_probe,
        lines=timed_lines,
        clearance=clearance,
        cost_report=cost_report,
        warnings=warnings,
    )

    (out_dir / "audio_clearance.json").write_text(
        clearance.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "audio_kit_report.json").write_text(
        result.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return result
