"""Timed multi-line voiceover synthesis, safe tempo fitting, 48kHz PCM assembly, and SRT export."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.integrations.media_prep.ffmpeg_tools import find_ffmpeg, run_command
from app.integrations.plugin_contracts import CostReport

from .mixer import probe_audio
from .schemas import AudioProbe, TimedLineResult, VoiceLineInput
from .tts_providers import TTSLineUsage, TTSProvider, aggregate_tts_cost

_MAX_SAFE_TEMPO = 1.25
_MIN_SAFE_TEMPO = 0.85


def format_srt_timestamp(ms: int) -> str:
    ms = max(0, ms)
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def build_srt(lines: list[TimedLineResult]) -> str:
    blocks: list[str] = []
    for line in lines:
        blocks.append(
            "\n".join(
                [
                    str(line.index),
                    f"{format_srt_timestamp(line.start_ms)} --> "
                    f"{format_srt_timestamp(line.speech_end_ms)}",
                    line.text,
                ]
            )
        )
    return "\n\n".join(blocks) + "\n"


def _normalize_line_wav(
    src: Path,
    dst: Path,
    *,
    tempo: float = 1.0,
    pad_to_ms: int | None = None,
    sample_rate: int = 48000,
    ffmpeg_bin: str | None = None,
) -> None:
    ffmpeg = ffmpeg_bin or find_ffmpeg()
    filters: list[str] = []
    if abs(tempo - 1.0) > 0.005:
        filters.append(f"atempo={tempo:.4f}")
    if pad_to_ms is not None:
        dur_s = pad_to_ms / 1000.0
        filters.append(f"apad=whole_dur={dur_s:.4f}")
        filters.append(f"atrim=duration={dur_s:.4f}")
        filters.append("asetpts=PTS-STARTPTS")

    cmd = [ffmpeg, "-nostdin", "-y", "-i", str(src)]
    if filters:
        cmd.extend(["-af", ",".join(filters)])
    cmd.extend(["-ar", str(sample_rate), "-ac", "1", "-c:a", "pcm_s16le", str(dst)])
    run_command(cmd, timeout=60.0)


def _generate_silence_wav(
    out_path: Path,
    *,
    duration_ms: int,
    sample_rate: int = 48000,
    ffmpeg_bin: str | None = None,
) -> None:
    ffmpeg = ffmpeg_bin or find_ffmpeg()
    dur_s = max(0.001, duration_ms / 1000.0)
    run_command(
        [
            ffmpeg,
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r={sample_rate}:cl=mono",
            "-t",
            f"{dur_s:.4f}",
            "-c:a",
            "pcm_s16le",
            str(out_path),
        ],
        timeout=30.0,
    )


def synthesize_timed_voiceover(
    lines: list[VoiceLineInput],
    *,
    provider: TTSProvider,
    out_voice_wav: Path,
    out_timing_json: Path,
    out_srt: Path,
    voice: str = "alloy",
    default_gap_ms: int = 180,
    sample_rate: int = 48000,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> tuple[list[TimedLineResult], AudioProbe, CostReport]:
    """Synthesize multi-line voiceover with optional per-line target slot fitting and SRT export."""
    if not lines:
        raise ValueError("lines 不能为空。")

    ffmpeg = ffmpeg_bin or find_ffmpeg()
    out_voice_wav.parent.mkdir(parents=True, exist_ok=True)
    out_timing_json.parent.mkdir(parents=True, exist_ok=True)
    out_srt.parent.mkdir(parents=True, exist_ok=True)

    timed: list[TimedLineResult] = []
    usages: list[TTSLineUsage] = []

    with tempfile.TemporaryDirectory(prefix="audio-kit-vo-", dir=out_voice_wav.parent) as tmp_str:
        tmp = Path(tmp_str)
        concat_parts: list[Path] = []
        cursor_ms = 0

        for idx, item in enumerate(lines, start=1):
            line_id = item.line_id or f"L{idx:03d}"
            raw_audio = tmp / f"{line_id}_raw.wav"
            norm_audio = tmp / f"{line_id}_norm.wav"
            final_audio = tmp / f"{line_id}_final.wav"

            usage = provider.synthesize(item.text, raw_audio, voice=voice, speed=item.speed)
            usages.append(usage)

            _normalize_line_wav(raw_audio, norm_audio, sample_rate=sample_rate, ffmpeg_bin=ffmpeg)
            natural_probe = probe_audio(norm_audio, ffmpeg_bin=ffmpeg, ffprobe_bin=ffprobe_bin)
            speech_ms = natural_probe.duration_ms

            applied_tempo = 1.0
            needs_review = False
            review_note: str | None = None
            gap_ms = default_gap_ms if item.gap_after_ms is None else item.gap_after_ms

            if item.target_duration_ms is not None:
                target_ms = item.target_duration_ms
                if speech_ms > target_ms:
                    needed = speech_ms / target_ms
                    if needed <= _MAX_SAFE_TEMPO:
                        applied_tempo = round(needed, 4)
                    else:
                        applied_tempo = _MAX_SAFE_TEMPO
                        needs_review = True
                        review_note = (
                            f"自然口播 {speech_ms}ms 超出目标槽位 {target_ms}ms,"
                            f"已限幅加速至 {_MAX_SAFE_TEMPO}x,建议精简文案。"
                        )
                    _normalize_line_wav(
                        norm_audio,
                        final_audio,
                        tempo=applied_tempo,
                        sample_rate=sample_rate,
                        ffmpeg_bin=ffmpeg,
                    )
                    fitted_probe = probe_audio(
                        final_audio, ffmpeg_bin=ffmpeg, ffprobe_bin=ffprobe_bin
                    )
                    speech_ms = fitted_probe.duration_ms
                    segment_ms = speech_ms
                    gap_ms = 0
                else:
                    # Speech fits inside target slot: pad trailing silence to hit target_ms cleanly.
                    _normalize_line_wav(
                        norm_audio,
                        final_audio,
                        pad_to_ms=target_ms,
                        sample_rate=sample_rate,
                        ffmpeg_bin=ffmpeg,
                    )
                    segment_ms = target_ms
                    gap_ms = 0
            else:
                final_audio = norm_audio
                is_last = idx == len(lines)
                effective_gap = 0 if is_last else gap_ms
                segment_ms = speech_ms + effective_gap
                gap_ms = effective_gap

            concat_parts.append(final_audio)
            if gap_ms > 0:
                gap_wav = tmp / f"{line_id}_gap.wav"
                _generate_silence_wav(
                    gap_wav, duration_ms=gap_ms, sample_rate=sample_rate, ffmpeg_bin=ffmpeg
                )
                concat_parts.append(gap_wav)

            timed.append(
                TimedLineResult(
                    index=idx,
                    line_id=line_id,
                    text=item.text,
                    start_ms=cursor_ms,
                    speech_end_ms=cursor_ms + speech_ms,
                    end_ms=cursor_ms + segment_ms,
                    speech_duration_ms=speech_ms,
                    segment_duration_ms=segment_ms,
                    target_duration_ms=item.target_duration_ms,
                    applied_tempo=applied_tempo,
                    needs_human_review=needs_review,
                    review_note=review_note,
                )
            )
            cursor_ms += segment_ms

        concat_list = tmp / "voice_concat.txt"
        concat_list.write_text(
            "".join(f"file '{p.name}'\n" for p in concat_parts),
            encoding="utf-8",
        )
        run_command(
            [
                ffmpeg,
                "-nostdin",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c:a",
                "pcm_s16le",
                "-ar",
                str(sample_rate),
                "-ac",
                "1",
                str(out_voice_wav.resolve()),
            ],
            timeout=120.0,
        )

    voice_probe = probe_audio(out_voice_wav, ffmpeg_bin=ffmpeg, ffprobe_bin=ffprobe_bin)
    if voice_probe.is_effectively_silent:
        raise RuntimeError(f"生成的口播音轨为静音(mean_volume={voice_probe.mean_volume_db} dB)。")

    out_srt.write_text(build_srt(timed), encoding="utf-8")
    cost_report = aggregate_tts_cost(provider, usages)
    out_timing_json.write_text(
        json.dumps(
            {
                "provider": provider.provider_name,
                "model": provider.model_name,
                "voice": voice,
                "audio_path": str(out_voice_wav.resolve()),
                "duration_ms": voice_probe.duration_ms,
                "lines": [line.model_dump() for line in timed],
                "cost_report": cost_report.model_dump(),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return timed, voice_probe, cost_report
