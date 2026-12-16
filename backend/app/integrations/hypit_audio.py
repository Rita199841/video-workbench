"""Offline, approved mono stems and absolute word cues for a single locked cut."""

import hashlib
import struct
import sys
import unicodedata
import wave
from array import array
from pathlib import Path
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

FPS = 30
MAX_BYTES = 6_000_000
RATE = 48000
SAMPLES_PER_MS = RATE // 1000


def frame_at(ms: int) -> int:
    return (ms * FPS + 500) // 1000


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Stem(_Input):
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    evidence_id: UUID
    rights: Literal["original_voice", "commercial_music"]
    allow_project_export: StrictBool


class Word(_Input):
    shot_number: int = Field(ge=1, le=60, strict=True)
    text: str = Field(min_length=1, max_length=128, pattern=r"^[^\s\x00]+$")
    start_ms: int = Field(ge=0, lt=60_000, strict=True)
    end_ms: int = Field(ge=1, le=60_000, strict=True)


def _matches(text: str, tokens: list[str]) -> bool:
    # Allow unspaced CJK boundaries without changing e.g. "nowhere" into "now here".
    remaining = " ".join(text.split())
    for i, token in enumerate(tokens):
        if i:
            if remaining.startswith(" "):
                remaining = remaining[1:]
            elif not all(
                unicodedata.category(c) != "Cn" and unicodedata.east_asian_width(c) in "WF"
                for c in (tokens[i - 1][-1], token[0])
            ):
                return False
        if not remaining.startswith(token):
            return False
        remaining = remaining[len(token) :]
    return bool(tokens) and not remaining


class AudioPlan(_Input):
    narration: Stem
    score: Stem
    words: tuple[Word, ...] = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def check_stems(self) -> Self:
        if (
            self.narration.rights != "original_voice"
            or self.score.rights != "commercial_music"
            or not self.narration.allow_project_export
            or not self.score.allow_project_export
            or self.narration.evidence_id.int == 0
            or self.score.evidence_id.int == 0
            or self.narration.sha256 == self.score.sha256
        ):
            raise ValueError("请核实独立原创配音、商用音乐及工程包分发授权。")
        return self

    def validate_timeline(self, shots: list[dict]) -> int:
        start = last = i = 0
        for number, shot in enumerate(shots, 1):
            end = start + shot["duration_ms"]
            tokens = []
            while i < len(self.words) and self.words[i].shot_number == number:
                cue = self.words[i]
                if (
                    cue.start_ms < max(start, last)
                    or cue.end_ms > end
                    or frame_at(cue.start_ms) >= frame_at(cue.end_ms)
                ):
                    raise ValueError(f"第 {number} 镜的词时间重叠、越界或不足一帧。")
                tokens.append(cue.text)
                last = cue.end_ms
                i += 1
            for text in (shot["subtitle"], shot.get("voiceover") or shot["subtitle"]):
                if not _matches(text, tokens):
                    raise ValueError(f"第 {number} 镜的词表与锁定的字幕或口播不符。")
            start = end
        if i != len(self.words):
            raise ValueError("有无法对应镜头的逐词时间码。")
        return start


def verify_mix(path: Path, frames: int) -> None:
    samples = array("h", path.read_bytes())
    if sys.byteorder != "little":
        samples.byteswap()
    if (
        not samples
        or abs(len(samples) - frames * (RATE // FPS)) > RATE // FPS
        or max(samples) - min(samples) < 64
    ):
        raise RuntimeError("成片混音静音或解码时长异常。")


def _read(path: Path, stem: Stem, ms: int) -> array:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("请提供本地 PCM WAV 文件。")
    with path.open("rb") as source:
        return decode_pcm(source.read(MAX_BYTES + 1), stem.sha256, ms)


def decode_pcm(data: bytes | bytearray, digest: str, ms: int) -> array:
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("音频指纹与授权记录不符。")
    expected = ms * SAMPLES_PER_MS
    # wave.getsampwidth rounds bits up to bytes and getnframes truncates partial frames.
    # Parse the bounded RIFF container directly so both tracks have one unambiguous layout.
    if (
        data[:4] != b"RIFF"
        or data[8:12] != b"WAVE"
        or int.from_bytes(data[4:8], "little") + 8 != len(data)
    ):
        raise ValueError("WAV 容器长度或文件头无效。")
    offset, pcm, samples = 12, False, None
    while offset < len(data):
        if offset + 8 > len(data):
            raise ValueError("WAV 数据块不完整。")
        tag, size = struct.unpack_from("<4sI", data, offset)
        start = offset + 8
        offset = start + size + size % 2
        if offset > len(data):
            raise ValueError("WAV 数据块越界。")
        if tag == b"fmt ":
            if pcm or size < 16:
                raise ValueError("WAV 格式块重复或不完整。")
            kind, channels, rate, bandwidth, align, bits = struct.unpack_from(
                "<HHIIHH", data, start
            )
            plain = kind == 1 and (
                size == 16 or (size == 18 and data[start + 16 : start + 18] == bytes(2))
            )
            extended = (
                kind == 0xFFFE
                and size == 40
                and struct.unpack_from("<HH", data, start + 16) == (22, 16)
                and data[start + 24 : start + 40]
                == bytes.fromhex("0100000000001000800000aa00389b71")
            )
            pcm = (plain or extended) and (channels, rate, bandwidth, align, bits) == (
                1,
                RATE,
                RATE * 2,
                2,
                16,
            )
            if not pcm:
                raise ValueError("请提供 48 kHz 单声道 16 位 PCM WAV。")
        elif tag == b"data":
            if not pcm or samples is not None or size != expected * 2 or not size:
                raise ValueError("请提供唯一且与分镜等长的 PCM 音轨。")
            samples = array("h", data[start : start + size])
    if samples is None:
        raise ValueError("WAV 缺少音频数据。")
    if sys.byteorder != "little":
        samples.byteswap()
    if len(samples) != expected or max(samples) - min(samples) < 64:
        raise ValueError("音频数据不完整或没有可用信号。")
    return samples


def _write(path: Path, pcm: array, peak: int) -> None:
    # Normalize the two stems separately; summed peaks stay below full scale.
    gain = peak / max(abs(min(pcm)), max(pcm))
    normalized = array("h", (round(sample * gain) for sample in pcm))
    if sys.byteorder != "little":
        normalized.byteswap()
    with wave.open(str(path), "wb") as track:
        track.setparams((1, 2, RATE, len(pcm), "NONE", "not compressed"))
        track.writeframes(normalized.tobytes())


def check_signals(plan: AudioPlan, voice: array, music: array) -> None:
    if voice == music:
        raise ValueError("两路音频不能使用相同的采样内容。")
    for word in plan.words:
        part = voice[word.start_ms * SAMPLES_PER_MS : word.end_ms * SAMPLES_PER_MS]
        if max(part) - min(part) < 64:
            raise ValueError("词时间码内没有可用配音信号。")


def prepare(
    directory: Path, shots: list[dict], plan: AudioPlan, narration: Path, score: Path
) -> None:
    ms = plan.validate_timeline(shots)
    voice = _read(narration, plan.narration, ms)
    music = _read(score, plan.score, ms)
    check_signals(plan, voice, music)
    _write(directory / "assets/narration.wav", voice, 22000)
    _write(directory / "assets/score.wav", music, 4200)
    (directory / "audio.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
