"""Pure-Python zero-copyright procedural UGC rhythm/ambient music bed generator.

Zero external libraries required (no numpy/scipy). Outputs 48kHz 16-bit PCM WAV.
Every generated track is procedurally synthesized on demand with zero third-party samples.
"""

from __future__ import annotations

import array
import math
import random
import wave
from pathlib import Path

from .schemas import BedMood

_MOOD_CONFIG: dict[BedMood, dict] = {
    "lifestyle_warm": {
        "bpm": 92.0,
        "chords": (
            (174.61, 220.00, 261.63),  # F major
            (130.81, 164.81, 196.00),  # C major
            (220.00, 261.63, 329.63),  # A minor
            (196.00, 246.94, 293.66),  # G major
        ),
        "bass_hz": 70.0,
        "kick_amp": 0.20,
        "snare_amp": 0.032,
        "hat_amp": 0.011,
        "pad_amp": 0.014,
    },
    "upbeat_clean": {
        "bpm": 112.0,
        "chords": (
            (261.63, 329.63, 392.00),  # C major
            (196.00, 246.94, 293.66),  # G major
            (220.00, 261.63, 329.63),  # A minor
            (174.61, 220.00, 261.63),  # F major
        ),
        "bass_hz": 82.41,
        "kick_amp": 0.23,
        "snare_amp": 0.038,
        "hat_amp": 0.014,
        "pad_amp": 0.012,
    },
    "minimal_ambient": {
        "bpm": 76.0,
        "chords": (
            (196.00, 293.66, 392.00),  # G5 open
            (164.81, 246.94, 329.63),  # E5 open
            (130.81, 196.00, 261.63),  # C5 open
            (146.83, 220.00, 293.66),  # D5 open
        ),
        "bass_hz": 65.41,
        "kick_amp": 0.0,
        "snare_amp": 0.0,
        "hat_amp": 0.005,
        "pad_amp": 0.018,
    },
}


def _add_tone(
    buf: list[float],
    sr: int,
    start_s: float,
    dur_s: float,
    freq: float,
    amp: float,
    attack_s: float = 0.02,
    release_s: float = 0.08,
) -> None:
    total = len(buf)
    start_idx = max(0, int(start_s * sr))
    length = min(total - start_idx, int(dur_s * sr))
    if length <= 0 or amp <= 0:
        return
    attack_n = min(length, max(1, int(attack_s * sr)))
    release_n = min(length, max(1, int(release_s * sr)))
    two_pi_f = 2.0 * math.pi * freq / sr

    for i in range(length):
        env = 1.0
        if i < attack_n:
            env = i / attack_n
        if i >= length - release_n:
            env *= (length - 1 - i) / max(1, release_n)
        buf[start_idx + i] += amp * env * math.sin(two_pi_f * i)


def _add_kick(buf: list[float], sr: int, start_s: float, amp: float) -> None:
    if amp <= 0:
        return
    total = len(buf)
    start_idx = max(0, int(start_s * sr))
    length = min(total - start_idx, int(0.18 * sr))
    if length <= 0:
        return
    phase = 0.0
    inv_sr = 1.0 / sr
    for i in range(length):
        t = i * inv_sr
        freq = 92.0 * math.exp(-16.0 * t) + 44.0
        phase += 2.0 * math.pi * freq * inv_sr
        env = math.exp(-18.0 * t)
        buf[start_idx + i] += amp * math.sin(phase) * env


def _add_noise_hit(
    buf: list[float],
    sr: int,
    start_s: float,
    dur_s: float,
    amp: float,
    rng: random.Random,
    *,
    highpass: bool = False,
) -> None:
    if amp <= 0:
        return
    total = len(buf)
    start_idx = max(0, int(start_s * sr))
    length = min(total - start_idx, int(dur_s * sr))
    if length <= 0:
        return
    prev = 0.0
    decay_step = 7.0 / max(1, length)
    for i in range(length):
        sample = rng.gauss(0.0, 1.0)
        val = (sample - prev) if highpass else sample
        prev = sample
        buf[start_idx + i] += amp * val * math.exp(-decay_step * i)


def generate_ugc_bed(
    out_path: Path,
    *,
    duration_ms: int,
    mood: BedMood = "lifestyle_warm",
    sample_rate: int = 48000,
    seed: int = 24,
) -> Path:
    """Synthesize a clean, zero-copyright procedural UGC music bed WAV at exact duration_ms."""
    if duration_ms <= 0:
        raise ValueError("duration_ms 必须大于 0。")
    if sample_rate not in (44100, 48000):
        raise ValueError("sample_rate 仅支持 44100 或 48000。")

    cfg = _MOOD_CONFIG[mood]
    duration_s = duration_ms / 1000.0
    num_samples = max(1, round(duration_s * sample_rate))
    buf = [0.0] * num_samples
    rng = random.Random(seed)

    bpm = cfg["bpm"]
    beat = 60.0 / bpm
    bar = beat * 4.0
    chords = cfg["chords"]
    cycle_bars = len(chords)
    num_bars = math.ceil(duration_s / bar) + 1

    for bar_idx in range(num_bars):
        bar_start = bar_idx * bar
        if bar_start >= duration_s:
            break
        chord = chords[bar_idx % cycle_bars]
        for offset in (0.0, beat * 2.0):
            _add_tone(
                buf,
                sample_rate,
                bar_start + offset,
                beat * 1.8,
                cfg["bass_hz"],
                0.024,
                attack_s=0.04,
                release_s=0.18,
            )
        for note_idx, freq in enumerate(chord):
            _add_tone(
                buf,
                sample_rate,
                bar_start,
                bar,
                freq,
                cfg["pad_amp"] if note_idx == 0 else cfg["pad_amp"] * 0.65,
                attack_s=0.18,
                release_s=0.28,
            )

    total_beats = int(duration_s / beat) + 1
    for beat_idx in range(total_beats):
        t = beat_idx * beat
        if t >= duration_s:
            break
        _add_kick(buf, sample_rate, t, cfg["kick_amp"])
        if beat_idx % 4 in (1, 3):
            _add_noise_hit(buf, sample_rate, t, 0.09, cfg["snare_amp"], rng)
        for sub in range(2):
            _add_noise_hit(
                buf,
                sample_rate,
                t + sub * (beat / 2.0),
                0.035,
                cfg["hat_amp"],
                rng,
                highpass=True,
            )

    fade_n = min(num_samples // 2, int(0.6 * sample_rate))
    for i in range(fade_n):
        factor = i / max(1, fade_n)
        buf[i] *= factor
        buf[num_samples - 1 - i] *= factor

    pcm = array.array("h")
    for sample in buf:
        shaped = math.tanh(sample * 1.2) * 0.55
        clamped = max(-32768, min(32767, int(shaped * 32767.0)))
        pcm.append(clamped)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())
    return out_path.resolve()
