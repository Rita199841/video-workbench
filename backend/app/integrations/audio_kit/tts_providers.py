"""Pluggable TTS providers with standardized usage/cost reporting and rights classification.

Supported providers:
- `openai`: OpenAI Speech API (`gpt-4o-mini-tts`, `tts-1`, `tts-1-hd`)
- `dashscope`: OpenAI-compatible / DashScope TTS endpoint (e.g. CosyVoice / Qwen-TTS)
- `edge`: Optional local `edge-tts` preview-only provider (flagged non-commercial in clearance)
- `mock`: Pure-Python deterministic WAV synthesizer for CI and offline timing verification
"""

from __future__ import annotations

import array
import asyncio
import json
import math
import os
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Protocol

from app.integrations.media_prep.vision_providers import (
    HttpTransport,
    VisionProviderError,
    default_http_transport,
)
from app.integrations.plugin_contracts import CostReport

from .schemas import AudioRightsTier


class TTSProviderError(RuntimeError):
    """Raised when a TTS provider fails to synthesize audio."""


@dataclass(frozen=True)
class TTSLineUsage:
    char_count: int
    amount_cents: int | None
    pricing_source: str  # exact | estimated | zero_mock | unknown
    request_id: str | None = None


class TTSProvider(Protocol):
    provider_name: str
    model_name: str
    rights_tier: AudioRightsTier

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        voice: str,
        speed: float = 1.0,
    ) -> TTSLineUsage: ...


def _cents_from_chars(char_count: int, usd_per_1m_chars: float) -> int:
    if char_count <= 0 or usd_per_1m_chars <= 0:
        return 0
    usd = (char_count * usd_per_1m_chars) / 1_000_000.0
    return math.ceil(usd * 100.0)


class OpenAITTSProvider:
    """Commercial OpenAI Speech API (`POST /v1/audio/speech`) returning WAV audio + cost."""

    provider_name = "openai_tts"
    rights_tier: AudioRightsTier = "licensed_commercial_tts"

    # Approximate USD per 1M input characters ($15/1M for tts-1 / gpt-4o-mini-tts, $30/1M tts-1-hd)
    _CHAR_RATES_USD: ClassVar[dict[str, float]] = {
        "gpt-4o-mini-tts": 15.0,
        "tts-1": 15.0,
        "tts-1-hd": 30.0,
    }

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "gpt-4o-mini-tts",
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 90.0,
        transport: HttpTransport = default_http_transport,
    ) -> None:
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
        self.model_name = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        voice: str,
        speed: float = 1.0,
    ) -> TTSLineUsage:
        if not self.api_key:
            raise TTSProviderError("缺少 OPENAI_API_KEY,无法调用 OpenAI TTS。")
        payload = {
            "model": self.model_name,
            "voice": voice,
            "input": text,
            "response_format": "wav",
            "speed": max(0.25, min(4.0, speed)),
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = self._transport(
                "POST",
                f"{self.base_url}/audio/speech",
                headers,
                json.dumps(payload, ensure_ascii=False).encode(),
                self.timeout,
            )
        except VisionProviderError as exc:
            raise TTSProviderError(str(exc)) from exc

        if not resp.body:
            raise TTSProviderError("OpenAI TTS 返回空音频体。")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(resp.body)
        rate = self._CHAR_RATES_USD.get(self.model_name, 15.0)
        return TTSLineUsage(
            char_count=len(text),
            amount_cents=_cents_from_chars(len(text), rate),
            pricing_source="estimated",
            request_id=resp.headers.get("x-request-id"),
        )


class DashScopeTTSProvider:
    """OpenAI-compatible / DashScope commercial speech provider (e.g. Qwen-TTS / CosyVoice)."""

    provider_name = "dashscope_tts"
    rights_tier: AudioRightsTier = "licensed_commercial_tts"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "cosyvoice-v2",
        base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1",
        usd_per_1m_chars: float = 4.0,
        timeout: float = 90.0,
        transport: HttpTransport = default_http_transport,
    ) -> None:
        self.api_key = (
            api_key or os.environ.get("DASHSCOPE_API_KEY") or os.environ.get("TTS_API_KEY")
        )
        self.model_name = model
        self.base_url = base_url.rstrip("/")
        self.usd_per_1m_chars = usd_per_1m_chars
        self.timeout = timeout
        self._transport = transport

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        voice: str,
        speed: float = 1.0,
    ) -> TTSLineUsage:
        if not self.api_key:
            raise TTSProviderError("缺少 DASHSCOPE_API_KEY / TTS_API_KEY。")
        payload = {
            "model": self.model_name,
            "voice": voice,
            "input": text,
            "response_format": "wav",
            "speed": max(0.5, min(2.0, speed)),
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = self._transport(
                "POST",
                f"{self.base_url}/audio/speech",
                headers,
                json.dumps(payload, ensure_ascii=False).encode(),
                self.timeout,
            )
        except VisionProviderError as exc:
            raise TTSProviderError(str(exc)) from exc
        if not resp.body:
            raise TTSProviderError("DashScope TTS 返回空音频体。")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(resp.body)
        return TTSLineUsage(
            char_count=len(text),
            amount_cents=_cents_from_chars(len(text), self.usd_per_1m_chars),
            pricing_source="estimated",
            request_id=resp.headers.get("x-request-id"),
        )


class EdgeTTSProvider:
    """Optional free draft TTS using `edge-tts`; explicitly flagged non-commercial preview-only."""

    provider_name = "edge_tts"
    model_name = "edge-neural-preview"
    rights_tier: AudioRightsTier = "preview_only_non_commercial"

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        voice: str,
        speed: float = 1.0,
    ) -> TTSLineUsage:
        try:
            import edge_tts  # type: ignore[import-not-found]
        except ImportError as exc:
            raise TTSProviderError("未安装 `edge-tts`。如需免费草稿试听请先安装。") from exc

        pct = round((speed - 1.0) * 100)
        rate = f"{pct:+d}%"

        async def _run() -> None:
            comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with out_path.open("wb") as handle:
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        handle.write(chunk["data"])

        asyncio.run(_run())
        return TTSLineUsage(char_count=len(text), amount_cents=0, pricing_source="exact")


class MockTTSProvider:
    """Pure-Python deterministic speech-like WAV generator for CI and offline timing checks."""

    provider_name = "mock_tts"
    model_name = "mock-tts-v1"
    rights_tier: AudioRightsTier = "licensed_commercial_tts"

    def __init__(self, *, ms_per_char: float = 65.0, sample_rate: int = 48000) -> None:
        self.ms_per_char = ms_per_char
        self.sample_rate = sample_rate

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        voice: str,
        speed: float = 1.0,
    ) -> TTSLineUsage:
        del voice
        char_len = max(6, len(text.strip()))
        dur_s = max(0.45, min(12.0, (char_len * self.ms_per_char / 1000.0) / max(0.5, speed)))
        num_samples = max(1, round(dur_s * self.sample_rate))
        pcm = array.array("h")
        base_f = 185.0
        for i in range(num_samples):
            t = i / self.sample_rate
            # Speech-like syllable amplitude modulation (4.5 Hz) with warm harmonics.
            mod = 0.55 + 0.45 * math.sin(2.0 * math.pi * 4.5 * t)
            fade = min(1.0, i / 480.0, (num_samples - 1 - i) / 480.0)
            sig = (
                0.55 * math.sin(2.0 * math.pi * base_f * t)
                + 0.25 * math.sin(2.0 * math.pi * (base_f * 2.0) * t)
                + 0.12 * math.sin(2.0 * math.pi * (base_f * 3.0) * t)
            )
            val = sig * mod * fade * 0.42
            pcm.append(max(-32768, min(32767, int(val * 32767))))

        out_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.sample_rate)
            wav.writeframes(pcm.tobytes())
        return TTSLineUsage(char_count=len(text), amount_cents=0, pricing_source="zero_mock")


def aggregate_tts_cost(provider: TTSProvider, usages: list[TTSLineUsage]) -> CostReport:
    """Aggregate per-line TTS usage into a single CostReport for workbench paid.py."""
    total_chars = sum(u.char_count for u in usages)
    unknown = any(u.amount_cents is None for u in usages)
    total_cents = None if unknown else sum(u.amount_cents or 0 for u in usages)
    sources = {u.pricing_source for u in usages}
    if unknown:
        pricing_source = "unknown"
    elif sources == {"zero_mock"}:
        pricing_source = "zero_mock"
    elif "estimated" in sources:
        pricing_source = "estimated"
    else:
        pricing_source = "exact"
    last_req = next((u.request_id for u in reversed(usages) if u.request_id), None)
    return CostReport(
        provider=provider.provider_name,
        model=provider.model_name,
        slot="fast_utility",
        input_tokens=total_chars,
        output_tokens=0,
        amount_cents=total_cents,
        pricing_source=pricing_source,  # type: ignore[arg-type]
        needs_reconciliation=unknown,
        request_id=last_req,
    )


def build_tts_provider(
    name: str,
    *,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    transport: HttpTransport = default_http_transport,
) -> TTSProvider:
    key = name.strip().lower()
    if key == "openai":
        return OpenAITTSProvider(
            api_key=api_key,
            model=model or "gpt-4o-mini-tts",
            base_url=base_url or "https://api.openai.com/v1",
            transport=transport,
        )
    if key == "dashscope":
        return DashScopeTTSProvider(
            api_key=api_key,
            model=model or "cosyvoice-v2",
            base_url=base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1",
            transport=transport,
        )
    if key == "edge":
        return EdgeTTSProvider()
    if key == "mock":
        return MockTTSProvider()
    raise ValueError(f"不支持的 TTS provider: {name}(可选: openai, dashscope, edge, mock)")
