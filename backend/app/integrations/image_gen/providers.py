"""Pluggable image generation providers (DashScope / OpenAI / Mock) with CostReport."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import struct
import zlib
from pathlib import Path
from typing import Any, Protocol

from app.integrations.media_prep.vision_providers import (
    HttpTransport,
    VisionProviderError,
    default_http_transport,
)
from app.integrations.plugin_contracts import CostReport

from .schemas import ImageGenArtifact, ImageGenRequest

_MAX_REF_BYTES = 10 * 1024 * 1024
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_JPEG_SIG = b"\xff\xd8\xff"


class ImageProviderError(RuntimeError):
    """Raised when an image generation provider fails or returns invalid image bytes."""


class ImageProvider(Protocol):
    provider_name: str
    model_name: str

    def generate(self, request: ImageGenRequest, out_path: Path) -> ImageGenArtifact: ...


def _image_to_data_url(path: Path) -> str:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise ImageProviderError(f"参考图片不存在:{resolved}")
    if resolved.stat().st_size > _MAX_REF_BYTES:
        raise ImageProviderError(f"参考图片超过 10 MiB:{resolved}")
    mime, _ = mimetypes.guess_type(resolved.name)
    if not mime or not mime.startswith("image/"):
        raise ImageProviderError(f"无法识别参考图片格式:{resolved}")
    encoded = base64.b64encode(resolved.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _verify_image_bytes(content: bytes) -> None:
    if not (content.startswith(_PNG_SIG) or content.startswith(_JPEG_SIG)):
        raise ImageProviderError("供应商返回的数据不是有效的 PNG 或 JPEG 图片。")


def _decode_generation_response(
    payload: dict[str, Any],
    *,
    transport: HttpTransport,
    timeout: float,
) -> bytes:
    data = payload.get("data")
    if not isinstance(data, list) or not data or not isinstance(data[0], dict):
        raise ImageProviderError("供应商响应缺少有效的 `data` 图片列表。")
    first = data[0]
    encoded = first.get("b64_json")
    if isinstance(encoded, str) and encoded:
        try:
            content = base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise ImageProviderError("供应商返回了无效的 Base64 图片。") from exc
    else:
        url = first.get("url")
        if not isinstance(url, str) or not url:
            raise ImageProviderError("供应商响应缺少 `b64_json` 或 `url`。")
        try:
            resp = transport("GET", url, {}, None, timeout)
            content = resp.body
        except VisionProviderError as exc:
            raise ImageProviderError(f"下载生成图片失败:{exc}") from exc
    _verify_image_bytes(content)
    return content


def _save_artifact(
    *,
    content: bytes,
    out_path: Path,
    size: str,
    provider: str,
    model: str,
    request_id: str | None,
    cost_report: CostReport,
) -> ImageGenArtifact:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(content)
    return ImageGenArtifact(
        output_path=str(out_path.resolve()),
        size=size,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        provider=provider,
        model=model,
        request_id=request_id,
        cost_report=cost_report,
    )


class DashScopeImageProvider:
    """Alibaba Cloud Model Studio (DashScope) image generation / reference editing provider."""

    provider_name = "dashscope_image"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "qwen-image-2.1-turbo",
        base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1",
        cents_per_image: int = 3,
        timeout: float = 180.0,
        transport: HttpTransport = default_http_transport,
    ) -> None:
        self.api_key = api_key or os.environ.get("DASHSCOPE_API_KEY")
        self.model_name = model
        self.base_url = base_url.rstrip("/")
        self.cents_per_image = cents_per_image
        self.timeout = timeout
        self._transport = transport

    def generate(self, request: ImageGenRequest, out_path: Path) -> ImageGenArtifact:
        if not self.api_key:
            raise ImageProviderError("缺少 DASHSCOPE_API_KEY,无法调用百炼生图。")

        payload: dict[str, Any] = {
            "model": self.model_name,
            "prompt": request.prompt,
            "size": request.size,
            "n": 1,
            "response_format": "b64_json",
            "prompt_extend": request.prompt_extend,
            "watermark": request.watermark,
        }
        refs = [_image_to_data_url(Path(p)) for p in request.reference_paths]
        if refs:
            payload["image"] = refs[0] if len(refs) == 1 else refs
        if request.negative_prompt:
            payload["negative_prompt"] = request.negative_prompt

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = self._transport(
                "POST",
                f"{self.base_url}/images/generations",
                headers,
                json.dumps(payload, ensure_ascii=False).encode(),
                self.timeout,
            )
        except VisionProviderError as exc:
            raise ImageProviderError(str(exc)) from exc

        resp_json = json.loads(resp.body.decode("utf-8"))
        content = _decode_generation_response(
            resp_json, transport=self._transport, timeout=self.timeout
        )
        req_id = resp.headers.get("x-request-id") or resp_json.get("id")
        cost = CostReport(
            provider=self.provider_name,
            model=self.model_name,
            slot="creative_copy",
            amount_cents=self.cents_per_image,
            currency="USD",
            pricing_source="estimated",
            needs_reconciliation=False,
            request_id=req_id,
        )
        return _save_artifact(
            content=content,
            out_path=out_path,
            size=request.size,
            provider=self.provider_name,
            model=self.model_name,
            request_id=req_id,
            cost_report=cost,
        )


class OpenAIImageProvider:
    """OpenAI Image API (`POST /v1/images/generations`) provider with CostReport."""

    provider_name = "openai_image"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "gpt-image-1",
        base_url: str = "https://api.openai.com/v1",
        cents_per_image: int = 8,
        timeout: float = 180.0,
        transport: HttpTransport = default_http_transport,
    ) -> None:
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY")
        self.model_name = model
        self.base_url = base_url.rstrip("/")
        self.cents_per_image = cents_per_image
        self.timeout = timeout
        self._transport = transport

    def generate(self, request: ImageGenRequest, out_path: Path) -> ImageGenArtifact:
        if not self.api_key:
            raise ImageProviderError("缺少 OPENAI_API_KEY,无法调用 OpenAI 生图。")
        payload = {
            "model": self.model_name,
            "prompt": request.prompt,
            "size": request.size,
            "n": 1,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = self._transport(
                "POST",
                f"{self.base_url}/images/generations",
                headers,
                json.dumps(payload, ensure_ascii=False).encode(),
                self.timeout,
            )
        except VisionProviderError as exc:
            raise ImageProviderError(str(exc)) from exc

        resp_json = json.loads(resp.body.decode("utf-8"))
        content = _decode_generation_response(
            resp_json, transport=self._transport, timeout=self.timeout
        )
        req_id = resp.headers.get("x-request-id") or resp_json.get("id")
        cost = CostReport(
            provider=self.provider_name,
            model=self.model_name,
            slot="creative_copy",
            amount_cents=self.cents_per_image,
            currency="USD",
            pricing_source="estimated",
            needs_reconciliation=False,
            request_id=req_id,
        )
        return _save_artifact(
            content=content,
            out_path=out_path,
            size=request.size,
            provider=self.provider_name,
            model=self.model_name,
            request_id=req_id,
            cost_report=cost,
        )


def make_solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """Build a valid PNG byte stream in pure Python stdlib (no Pillow required)."""

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    return (
        _PNG_SIG
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=6))
        + _chunk(b"IEND", b"")
    )


class MockImageProvider:
    """Zero-cost deterministic PNG generator for CI and offline carousel packaging."""

    provider_name = "mock_image"
    model_name = "mock-image-v1"

    def generate(self, request: ImageGenRequest, out_path: Path) -> ImageGenArtifact:
        seed = hashlib.sha256(request.prompt.encode()).digest()
        rgb = (60 + seed[0] % 150, 60 + seed[1] % 150, 60 + seed[2] % 150)
        png_bytes = make_solid_png(64, 96, rgb)
        cost = CostReport(
            provider=self.provider_name,
            model=self.model_name,
            slot="creative_copy",
            amount_cents=0,
            pricing_source="zero_mock",
            needs_reconciliation=False,
        )
        return _save_artifact(
            content=png_bytes,
            out_path=out_path,
            size=request.size,
            provider=self.provider_name,
            model=self.model_name,
            request_id=None,
            cost_report=cost,
        )


def build_image_provider(
    name: str,
    *,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    transport: HttpTransport = default_http_transport,
) -> ImageProvider:
    key = name.strip().lower()
    if key == "dashscope":
        return DashScopeImageProvider(
            api_key=api_key,
            model=model or "qwen-image-2.1-turbo",
            base_url=base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1",
            transport=transport,
        )
    if key == "openai":
        return OpenAIImageProvider(
            api_key=api_key,
            model=model or "gpt-image-1",
            base_url=base_url or "https://api.openai.com/v1",
            transport=transport,
        )
    if key == "mock":
        return MockImageProvider()
    raise ValueError(f"不支持的 image provider: {name}(可选: dashscope, openai, mock)")
