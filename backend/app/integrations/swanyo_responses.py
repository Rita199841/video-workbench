"""One-shot Swanyo Responses transport for text-only creative jobs."""

import json
from http.client import HTTPException, HTTPSConnection

from app.integrations.video_analysis import (
    _HOST,
    _MAX_RESPONSE,
    _TIMEOUT,
    CreativeAIError,
    ModelSettings,
    _identifier,
    _receipt,
)


def request_body(
    model: str, prompt: str, text: str, name: str, schema: dict, max_tokens: int
) -> bytes:
    request = {
        "model": model,
        "instructions": prompt,
        "input": text,
        "stream": False,
        "store": False,
        "max_output_tokens": max_tokens,
        "text": {
            "format": {
                "type": "json_schema",
                "name": name,
                "strict": True,
                "schema": schema,
            }
        },
    }
    return json.dumps(request, ensure_ascii=False, allow_nan=False).encode()


def _decode(payload: bytes, usage: dict, key: str) -> dict:
    if len(payload) > _MAX_RESPONSE:
        raise ValueError
    response = json.loads(payload)
    usage["request_id"] = _identifier(response.get("id"), key)
    usage["model"] = _identifier(response.get("model"), key) or usage["model"]
    tokens = response.get("usage")
    for field in ("input_tokens", "output_tokens", "total_tokens"):
        count = tokens.get(field) if isinstance(tokens, dict) else None
        usage[field] = count if type(count) is int and 0 <= count < 2**63 else None

    if (
        response.get("status") != "completed"
        or response.get("error")
        or response.get("incomplete_details")
    ):
        raise ValueError
    texts = []
    for item in response["output"]:
        if item["type"] == "reasoning":
            continue
        if (
            item["type"] != "message"
            or item.get("role", "assistant") != "assistant"
            or item.get("status", "completed") != "completed"
        ):
            raise ValueError
        for part in item["content"]:
            if part["type"] != "output_text":
                raise ValueError
            texts.append(part["text"])
    data = json.loads("".join(texts))
    if not isinstance(data, dict):
        raise ValueError
    if key in json.dumps(data, ensure_ascii=False, allow_nan=False):
        raise ValueError
    return data


def request(
    body: bytes, config: ModelSettings, label: str, connection: type[HTTPSConnection]
) -> tuple[dict, dict]:
    key = config._key.get_secret_value()
    usage = {"provider": config.provider, "model": config.name}
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
    conn = connection(_HOST, timeout=_TIMEOUT)
    try:
        conn.request("POST", "/v1/responses", body, headers)
        response = conn.getresponse()
        usage.update(_receipt(response, key))
        if response.status != 200:
            raise CreativeAIError(
                f"{label}请求失败 HTTP {response.status}。请核实用量。", submitted=True, usage=usage
            )
        payload = response.read(_MAX_RESPONSE + 1)
    except (OSError, HTTPException):
        raise CreativeAIError(
            f"{label}模型连接异常。请核实费用。", submitted=True, usage=usage
        ) from None
    finally:
        conn.close()

    try:
        return _decode(payload, usage, key), usage
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, RecursionError):
        raise CreativeAIError(
            f"{label}结果不完整。请核实用量并人工复核。", submitted=True, usage=usage
        ) from None
