"""Pluggable `vision_analyst` providers for dynamic shot tagging.

Supported providers:
- `openai_astra`: GPT-6.3 Astra native audio-video comprehension via Responses API (`video_read`)
- `gemini`: Gemini 2.5 Pro / Flash multimodal REST API
- `openai_compat`: Qwen-VL-Max / DashScope / OpenAI-compatible vision endpoints via shot keyframes
- `mock`: Zero-cost deterministic provider for CI and local validation
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from app.integrations.plugin_contracts import (
    CategorySpec,
    CostReport,
    PackConfig,
    estimate_usd_cents,
)

from .proxy import ASTRA_MAX_BYTES
from .schemas import ShotCandidate, ShotTag, VideoProbe

# GPT-6.3 Astra pricing (USD per 1M tokens)
_ASTRA_SHORT_CONTEXT_LIMIT = 272_000
_ASTRA_RATES_STANDARD = (8.0, 40.0, 0.40)  # input, output, cached_input
_ASTRA_RATES_LONG = (16.0, 60.0, 0.80)


class VisionProviderError(RuntimeError):
    """Raised when a vision model provider fails or returns invalid structured data."""


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)


HttpBody = bytes | Iterable[bytes] | None
HttpTransport = Callable[[str, str, dict[str, str], HttpBody, float], HttpResponse]


def default_http_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body: HttpBody,
    timeout: float,
) -> HttpResponse:
    """Zero-dependency HTTP transport built on stdlib urllib."""
    req = urllib.request.Request(url=url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return HttpResponse(status=resp.status, body=resp.read(), headers=resp_headers)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:800]
        raise VisionProviderError(f"HTTP {exc.code} calling {url}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise VisionProviderError(f"Network error calling {url}: {exc.reason}") from exc


@dataclass(frozen=True)
class VisionTagRequest:
    """Normalized request passed to any `vision_analyst` provider."""

    source_probe: VideoProbe
    proxy_path: Path | None
    shots: list[ShotCandidate]
    categories: list[CategorySpec]
    pack_config: PackConfig
    skill_prompt: str
    output_schema: dict[str, Any]
    min_confidence: float = 0.65


class VisionProvider(Protocol):
    """Common interface for all `vision_analyst` slot implementations."""

    def tag_shots(self, request: VisionTagRequest) -> tuple[list[ShotTag], CostReport]: ...


def build_tagging_user_payload(
    request: VisionTagRequest,
    active_shots: list[ShotCandidate],
) -> str:
    """Serialize dynamic categories, project pack context, and exact local shot timestamps."""
    payload = {
        "locale": request.pack_config.get("locale") or "en-US",
        "brief": request.pack_config.get("brief"),
        "tone": request.pack_config.get("tone"),
        "video": {
            "width": request.source_probe.width,
            "height": request.source_probe.height,
            "fps": request.source_probe.fps,
            "duration_ms": request.source_probe.duration_ms,
            "has_audio": request.source_probe.has_audio,
        },
        "allowed_categories": [cat.model_dump() for cat in request.categories],
        "shots": [
            {
                "shot_id": s.shot_id,
                "shot_index": s.shot_index,
                "start_ms": s.start_ms,
                "end_ms": s.end_ms,
                "duration_ms": s.duration_ms,
            }
            for s in active_shots
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def normalize_provider_tags(
    raw_items: list[dict[str, Any]],
    all_shots: list[ShotCandidate],
    categories: list[CategorySpec],
    *,
    min_confidence: float,
) -> list[ShotTag]:
    """Guarantee 1:1 shot alignment, valid category codes, black rejection, and review flags."""
    allowed_codes = {cat.code for cat in categories}
    by_id: dict[str, dict[str, Any]] = {}
    for item in raw_items:
        sid = item.get("shot_id")
        if isinstance(sid, str) and sid:
            by_id[sid] = item

    results: list[ShotTag] = []
    for shot in all_shots:
        if shot.is_black_filtered:
            results.append(
                ShotTag(
                    shot_id=shot.shot_id,
                    category_code="UNKNOWN",
                    confidence=1.0,
                    visual_summary="Local pre-filter flagged this segment as mostly black/blank.",
                    audio_cue="",
                    quality_score=0.0,
                    usable=False,
                    reject_reason="black_frame_filtered",
                    recommended_role="UNASSIGNED",
                    needs_human_review=False,
                )
            )
            continue

        raw = by_id.get(shot.shot_id)
        if raw is None:
            results.append(
                ShotTag(
                    shot_id=shot.shot_id,
                    category_code="UNKNOWN",
                    confidence=0.0,
                    visual_summary="Provider response omitted this shot; requires manual review.",
                    audio_cue="",
                    quality_score=0.0,
                    usable=False,
                    reject_reason="missing_model_output",
                    recommended_role="UNASSIGNED",
                    needs_human_review=True,
                )
            )
            continue

        code = str(raw.get("category_code") or "UNKNOWN").strip().upper()
        if code not in allowed_codes:
            code = "UNKNOWN"

        secondaries = [
            str(c).strip().upper()
            for c in (raw.get("secondary_categories") or [])
            if str(c).strip().upper() in allowed_codes and str(c).strip().upper() != code
        ][:4]

        confidence = float(raw.get("confidence", 0.0))
        confidence = max(0.0, min(1.0, round(confidence, 4)))
        quality = float(raw.get("quality_score", 0.75))
        quality = max(0.0, min(1.0, round(quality, 4)))
        usable = bool(raw.get("usable", True))
        if code == "UNKNOWN":
            needs_review = True
        else:
            needs_review = bool(raw.get("needs_human_review", False)) or (
                usable and confidence < min_confidence
            )

        role = str(raw.get("recommended_role") or "UNASSIGNED").strip()
        if role not in ("钩子", "铺垫", "背书", "对比", "使用", "CTA", "UNASSIGNED"):
            role = "UNASSIGNED"

        summary = str(raw.get("visual_summary") or "No summary returned.").strip()[:500]
        audio_cue = str(raw.get("audio_cue") or "").strip()[:300]
        reject_reason = raw.get("reject_reason")
        if reject_reason is not None:
            reject_reason = str(reject_reason).strip()[:200] or None

        results.append(
            ShotTag(
                shot_id=shot.shot_id,
                category_code=code,  # type: ignore[arg-type]
                secondary_categories=secondaries,  # type: ignore[arg-type]
                confidence=confidence,
                visual_summary=summary,
                audio_cue=audio_cue,
                quality_score=quality,
                usable=usable,
                reject_reason=reject_reason,
                recommended_role=role,  # type: ignore[arg-type]
                needs_human_review=needs_review,
            )
        )
    return results


def _token_pair(usage: object, first: str, second: str) -> bool:
    """An explicit zero is valid. Absent or partial counters cannot price a call."""
    return isinstance(usage, dict) and all(
        type(usage.get(key)) is int and usage[key] >= 0 for key in (first, second)
    )


def _build_multipart_file_body(
    *,
    field_name: str,
    filename: str,
    content_type: str,
    file_path: Path,
    extra_fields: dict[str, str],
) -> tuple[Iterator[bytes], str, int]:
    boundary = f"----WorkbenchPlugins{uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in extra_fields.items():
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
        chunks.append(f"{v}\r\n".encode())
    chunks.append(f"--{boundary}\r\n".encode("ascii"))
    chunks.append(
        (
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
    )
    prefix = b"".join(chunks)
    suffix = f"\r\n--{boundary}--\r\n".encode("ascii")

    def stream() -> Iterator[bytes]:
        yield prefix
        with file_path.open("rb") as data:
            while chunk := data.read(1024 * 1024):
                yield chunk
        yield suffix

    size = len(prefix) + file_path.stat().st_size + len(suffix)
    return stream(), f"multipart/form-data; boundary={boundary}", size


def _extract_json_from_text(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise VisionProviderError(f"模型输出不是合法 JSON:{exc}") from exc
    if not isinstance(parsed, dict):
        raise VisionProviderError("模型输出顶层必须是 JSON 对象。")
    return parsed


class OpenAIAstraProvider:
    """GPT-6.3 Astra native video+audio tagger using OpenAI Files API + Responses `video_read`."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "gpt-6.3-astra",
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 180.0,
        cleanup_uploaded_file: bool = True,
        transport: HttpTransport = default_http_transport,
    ) -> None:
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.cleanup_uploaded_file = cleanup_uploaded_file
        self._transport = transport

    def _auth_headers(self) -> dict[str, str]:
        if not self.api_key:
            raise VisionProviderError("缺少 OPENAI_API_KEY,无法调用 GPT-6.3 Astra。")
        return {"Authorization": f"Bearer {self.api_key}"}

    def _upload_proxy(self, video_path: Path) -> str:
        size = video_path.stat().st_size
        if size > ASTRA_MAX_BYTES:
            raise VisionProviderError(
                f"代理视频超过 GPT-6.3 Astra 512 MiB 上限(当前 {size} bytes),请先降低码率。"
            )
        body, content_type, length = _build_multipart_file_body(
            field_name="file",
            filename="preview.mp4",
            content_type="video/mp4",
            file_path=video_path,
            extra_fields={"purpose": "user_data"},
        )
        headers = {
            **self._auth_headers(),
            "Content-Type": content_type,
            "Content-Length": str(length),
        }
        resp = self._transport("POST", f"{self.base_url}/files", headers, body, self.timeout)
        data = json.loads(resp.body.decode("utf-8"))
        file_id = data.get("id")
        if not file_id:
            raise VisionProviderError(f"OpenAI Files API 未返回 file id: {data}")
        return str(file_id)

    def _delete_file(self, file_id: str) -> None:
        try:
            self._transport(
                "DELETE",
                f"{self.base_url}/files/{file_id}",
                self._auth_headers(),
                None,
                30.0,
            )
        except VisionProviderError:
            pass

    @staticmethod
    def _extract_response_text(resp_json: dict[str, Any]) -> str:
        if isinstance(resp_json.get("output_text"), str) and resp_json["output_text"].strip():
            return resp_json["output_text"]
        for item in resp_json.get("output", []):
            if item.get("type") != "message":
                continue
            for content in item.get("content", []):
                if content.get("type") in ("output_text", "text") and content.get("text"):
                    return str(content["text"])
        raise VisionProviderError("GPT-6.3 Astra 响应中未找到文本输出。")

    def _compute_cost(self, resp_json: dict[str, Any]) -> CostReport:
        usage = resp_json.get("usage")
        request_id = resp_json.get("id")
        if not _token_pair(usage, "input_tokens", "output_tokens"):
            return CostReport(
                provider="openai_astra",
                model=self.model,
                slot="vision_analyst",
                amount_cents=None,
                pricing_source="unknown",
                needs_reconciliation=True,
                request_id=request_id,
            )
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        details = usage.get("input_tokens_details") or {}
        cached_tok = int(details.get("cached_tokens") or 0)
        in_rate, out_rate, cached_rate = (
            _ASTRA_RATES_LONG if in_tok > _ASTRA_SHORT_CONTEXT_LIMIT else _ASTRA_RATES_STANDARD
        )
        cents = estimate_usd_cents(
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_input_tokens=cached_tok,
            input_usd_per_1m=in_rate,
            output_usd_per_1m=out_rate,
            cached_input_usd_per_1m=cached_rate,
        )
        return CostReport(
            provider="openai_astra",
            model=self.model,
            slot="vision_analyst",
            input_tokens=in_tok,
            cached_input_tokens=cached_tok,
            output_tokens=out_tok,
            amount_cents=cents,
            currency="USD",
            pricing_source="exact",
            needs_reconciliation=False,
            request_id=request_id,
        )

    def tag_shots(self, request: VisionTagRequest) -> tuple[list[ShotTag], CostReport]:
        active_shots = [s for s in request.shots if not s.is_black_filtered]
        if not active_shots:
            tags = normalize_provider_tags(
                [], request.shots, request.categories, min_confidence=request.min_confidence
            )
            return tags, CostReport(
                provider="openai_astra",
                model=self.model,
                slot="vision_analyst",
                amount_cents=0,
                pricing_source="exact",
            )

        video_to_upload = request.proxy_path or Path(request.source_probe.source_path)
        file_id = self._upload_proxy(video_to_upload)
        try:
            user_text = build_tagging_user_payload(request, active_shots)
            payload = {
                "model": self.model,
                "tools": [{"type": "video_read"}],
                "instructions": request.skill_prompt,
                "input": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "input_file", "file_id": file_id},
                            {"type": "input_text", "text": user_text},
                        ],
                    }
                ],
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "shot_tagging_output",
                        "strict": True,
                        "schema": request.output_schema,
                    }
                },
            }
            headers = {**self._auth_headers(), "Content-Type": "application/json"}
            resp = self._transport(
                "POST",
                f"{self.base_url}/responses",
                headers,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                self.timeout,
            )
            resp_json = json.loads(resp.body.decode("utf-8"))
        finally:
            if self.cleanup_uploaded_file:
                self._delete_file(file_id)

        parsed = _extract_json_from_text(self._extract_response_text(resp_json))
        raw_shots = parsed.get("shots", [])
        if not isinstance(raw_shots, list):
            raise VisionProviderError("模型输出缺少 `shots` 数组。")

        tags = normalize_provider_tags(
            raw_shots,
            request.shots,
            request.categories,
            min_confidence=request.min_confidence,
        )
        return tags, self._compute_cost(resp_json)


class OpenAICompatibleVisionProvider:
    """Multimodal keyframe tagger for Qwen-VL-Max (DashScope) or any OpenAI-compatible gateway."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "qwen-vl-max",
        base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1",
        input_usd_per_1m: float = 0.80,
        output_usd_per_1m: float = 3.20,
        timeout: float = 120.0,
        transport: HttpTransport = default_http_transport,
    ) -> None:
        self.api_key = (
            api_key or os.environ.get("VISION_API_KEY") or os.environ.get("DASHSCOPE_API_KEY")
        )
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.input_usd_per_1m = input_usd_per_1m
        self.output_usd_per_1m = output_usd_per_1m
        self.timeout = timeout
        self._transport = transport

    def tag_shots(self, request: VisionTagRequest) -> tuple[list[ShotTag], CostReport]:
        active_shots = [s for s in request.shots if not s.is_black_filtered]
        if not active_shots:
            tags = normalize_provider_tags(
                [], request.shots, request.categories, min_confidence=request.min_confidence
            )
            return tags, CostReport(
                provider="openai_compat",
                model=self.model,
                slot="vision_analyst",
                amount_cents=0,
                pricing_source="exact",
            )
        if not self.api_key:
            raise VisionProviderError("缺少 VISION_API_KEY / DASHSCOPE_API_KEY。")

        content_parts: list[dict[str, Any]] = [
            {"type": "text", "text": build_tagging_user_payload(request, active_shots)}
        ]
        for shot in active_shots:
            if shot.thumbnail_path and Path(shot.thumbnail_path).is_file():
                b64 = base64.b64encode(Path(shot.thumbnail_path).read_bytes()).decode("ascii")
                content_parts.append({"type": "text", "text": f"Keyframe for {shot.shot_id}:"})
                content_parts.append(
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
                )

        payload = {
            "model": self.model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": request.skill_prompt},
                {"role": "user", "content": content_parts},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        resp = self._transport(
            "POST",
            f"{self.base_url}/chat/completions",
            headers,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            self.timeout,
        )
        resp_json = json.loads(resp.body.decode("utf-8"))
        choices = resp_json.get("choices") or []
        if not choices:
            raise VisionProviderError("OpenAI-compatible 网关未返回 choices。")
        text = choices[0]["message"]["content"]
        parsed = _extract_json_from_text(str(text))
        raw_shots = parsed.get("shots", [])
        if not isinstance(raw_shots, list):
            raise VisionProviderError("模型输出缺少 `shots` 数组。")

        usage = resp_json.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        cents = (
            estimate_usd_cents(
                input_tokens=in_tok,
                output_tokens=out_tok,
                input_usd_per_1m=self.input_usd_per_1m,
                output_usd_per_1m=self.output_usd_per_1m,
            )
            if _token_pair(usage, "prompt_tokens", "completion_tokens")
            else None
        )
        cost = CostReport(
            provider="openai_compat",
            model=self.model,
            slot="vision_analyst",
            input_tokens=in_tok,
            output_tokens=out_tok,
            amount_cents=cents,
            pricing_source="estimated" if cents is not None else "unknown",
            needs_reconciliation=cents is None,
            request_id=resp_json.get("id"),
        )
        tags = normalize_provider_tags(
            raw_shots,
            request.shots,
            request.categories,
            min_confidence=request.min_confidence,
        )
        return tags, cost


class GeminiVisionProvider:
    """Gemini 2.5 Pro/Flash keyframe-based multimodal fallback over REST API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "gemini-2.5-flash",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        input_usd_per_1m: float = 0.30,
        output_usd_per_1m: float = 2.50,
        timeout: float = 120.0,
        transport: HttpTransport = default_http_transport,
    ) -> None:
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.input_usd_per_1m = input_usd_per_1m
        self.output_usd_per_1m = output_usd_per_1m
        self.timeout = timeout
        self._transport = transport

    def tag_shots(self, request: VisionTagRequest) -> tuple[list[ShotTag], CostReport]:
        active_shots = [s for s in request.shots if not s.is_black_filtered]
        if not active_shots:
            tags = normalize_provider_tags(
                [], request.shots, request.categories, min_confidence=request.min_confidence
            )
            return tags, CostReport(
                provider="gemini",
                model=self.model,
                slot="vision_analyst",
                amount_cents=0,
                pricing_source="exact",
            )
        if not self.api_key:
            raise VisionProviderError("缺少 GEMINI_API_KEY。")

        parts: list[dict[str, Any]] = [
            {"text": request.skill_prompt},
            {"text": build_tagging_user_payload(request, active_shots)},
        ]
        for shot in active_shots:
            if shot.thumbnail_path and Path(shot.thumbnail_path).is_file():
                b64 = base64.b64encode(Path(shot.thumbnail_path).read_bytes()).decode("ascii")
                parts.append({"text": f"Keyframe for {shot.shot_id}:"})
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})

        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
        url = f"{self.base_url}/models/{self.model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }
        resp = self._transport(
            "POST",
            url,
            headers,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            self.timeout,
        )
        resp_json = json.loads(resp.body.decode("utf-8"))
        candidates = resp_json.get("candidates") or []
        if not candidates:
            raise VisionProviderError("Gemini 未返回 candidates。")
        text = candidates[0]["content"]["parts"][0]["text"]
        parsed = _extract_json_from_text(str(text))
        raw_shots = parsed.get("shots", [])
        if not isinstance(raw_shots, list):
            raise VisionProviderError("模型输出缺少 `shots` 数组。")

        usage = resp_json.get("usageMetadata") or {}
        in_tok = int(usage.get("promptTokenCount") or 0)
        out_tok = int(usage.get("candidatesTokenCount") or 0)
        cents = (
            estimate_usd_cents(
                input_tokens=in_tok,
                output_tokens=out_tok,
                input_usd_per_1m=self.input_usd_per_1m,
                output_usd_per_1m=self.output_usd_per_1m,
            )
            if _token_pair(usage, "promptTokenCount", "candidatesTokenCount")
            else None
        )
        cost = CostReport(
            provider="gemini",
            model=self.model,
            slot="vision_analyst",
            input_tokens=in_tok,
            output_tokens=out_tok,
            amount_cents=cents,
            pricing_source="estimated" if cents is not None else "unknown",
            needs_reconciliation=cents is None,
        )
        tags = normalize_provider_tags(
            raw_shots,
            request.shots,
            request.categories,
            min_confidence=request.min_confidence,
        )
        return tags, cost


class MockVisionProvider:
    """Zero-cost deterministic vision provider for local smoke tests and CI."""

    def __init__(self, *, default_confidence: float = 0.88) -> None:
        self.default_confidence = default_confidence

    def tag_shots(self, request: VisionTagRequest) -> tuple[list[ShotTag], CostReport]:
        active = [s for s in request.shots if not s.is_black_filtered]
        cats = request.categories
        raw_items: list[dict[str, Any]] = []
        roles = ["钩子", "铺垫", "使用", "对比", "背书", "CTA"]
        for idx, shot in enumerate(active):
            if cats:
                cat = cats[idx % len(cats)]
                code = cat.code
                summary = (
                    f"[MOCK] Shot {shot.shot_index} ({shot.duration_ms}ms) matched `{cat.name}`."
                )
            else:
                code = "UNKNOWN"
                summary = (
                    f"[MOCK] Shot {shot.shot_index} ({shot.duration_ms}ms) "
                    "without configured categories."
                )
            raw_items.append(
                {
                    "shot_id": shot.shot_id,
                    "category_code": code,
                    "secondary_categories": [],
                    "confidence": self.default_confidence if cats else 0.0,
                    "visual_summary": summary,
                    "audio_cue": "ambient audio" if request.source_probe.has_audio else "silent",
                    "quality_score": 0.9,
                    "usable": True,
                    "reject_reason": None,
                    "recommended_role": roles[idx % len(roles)],
                    "needs_human_review": False,
                }
            )
        tags = normalize_provider_tags(
            raw_items,
            request.shots,
            request.categories,
            min_confidence=request.min_confidence,
        )
        return tags, CostReport(
            provider="mock",
            model="mock-vision-v1",
            slot="vision_analyst",
            input_tokens=0,
            output_tokens=0,
            amount_cents=0,
            pricing_source="zero_mock",
            needs_reconciliation=False,
        )


def build_vision_provider(
    provider_name: str,
    *,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    transport: HttpTransport = default_http_transport,
) -> VisionProvider:
    """Factory creating a configured `vision_analyst` provider by name."""
    name = provider_name.strip().lower()
    if name == "openai_astra":
        return OpenAIAstraProvider(
            api_key=api_key,
            model=model or "gpt-6.3-astra",
            base_url=base_url or "https://api.openai.com/v1",
            transport=transport,
        )
    if name == "gemini":
        return GeminiVisionProvider(
            api_key=api_key,
            model=model or "gemini-2.5-flash",
            base_url=base_url or "https://generativelanguage.googleapis.com/v1beta",
            transport=transport,
        )
    if name == "openai_compat":
        return OpenAICompatibleVisionProvider(
            api_key=api_key,
            model=model or "qwen-vl-max",
            base_url=base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1",
            transport=transport,
        )
    if name == "mock":
        return MockVisionProvider()
    raise ValueError(
        f"不支持的 vision provider: {provider_name}"
        "(可选: openai_astra, gemini, openai_compat, mock)"
    )
