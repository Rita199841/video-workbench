"""Synthetic responses only. No external network, credentials or production data."""

import base64
import json
import os
from unittest.mock import Mock

import pytest

from app.integrations import video_analysis as ai

VIDEO = b"\x00\x00\x00\x10ftypisomfixture"
REPORT = {
    "hook": "风车转动",
    "summary": "先转动后静止",
    "adaptation": "可用前后对比展示速度变化",
    "shots": [
        {
            "start_ms": 0,
            "end_ms": 1000,
            "visual": "叶片旋转后停下",
            "dialogue": "",
            "subtitle": "Wind",
            "transition": "",
            "audio": "风声",
            "rhythm": "先快后慢",
            "purpose": "演示",
            "hypothesis": "运动可能吸引注意力",
            "uncertain": False,
        },
    ],
}


def envelope(answer, finish="STOP"):
    return {
        "responseId": "request-42",
        "modelVersion": "gemini-3.7-flash",
        "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 8, "totalTokenCount": 21},
        "candidates": [
            {
                "finishReason": finish,
                "content": {"parts": [{"thought": True, "text": "internal"}, {"text": answer}]},
            }
        ],
    }


@pytest.fixture(autouse=True)
def transport(monkeypatch, tmp_path):
    monkeypatch.setitem(ai.MediaSettings.model_config, "env_file", None)
    monkeypatch.delenv("TRACK_B_MEDIA_SIGNING_KEY", raising=False)
    monkeypatch.setenv("TRACK_B_MEDIA_SIGNING_KEY_FILE", str(tmp_path / "preview.key"))
    monkeypatch.setitem(ai.ModelSettings.model_config, "env_file", None)
    for name in tuple(os.environ):
        if name.upper().startswith(("CREATIVE_", "SWANYO_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("SWANYO_API_KEY", "fixture-gateway")
    monkeypatch.setenv("CREATIVE_ANALYSIS_RESERVE_CENTS", "25")
    connection = Mock()
    monkeypatch.setattr(ai, "HTTPSConnection", connection)
    response = connection.return_value.getresponse.return_value
    response.getheader.side_effect = {
        "X-Swanyo-Amount-USD": "0.004500",
        "X-Vod-Task-Id": "vod-12",
        "Retry-After": "45",
    }.get
    response.status = 200
    response.read.return_value = json.dumps(envelope(json.dumps(REPORT))).encode()
    return connection, response


@pytest.mark.parametrize("duration", [1000, 9000])
def test_single_swanyo_video_request_and_receipt(transport, duration):
    conn, _ = transport
    route = ai.ModelSettings()
    assert route.configured and route.provider == "swanyo" and route.reserve_cents == 25
    report, usage = ai.analyze(VIDEO, duration, route)
    assert report == REPORT
    conn.assert_called_once_with("model.swanyo.com", timeout=120)
    request = conn.return_value.request
    request.assert_called_once()
    method, path, body, headers = request.call_args.args
    assert method == "POST" and path == "/v1beta/models/gemini-3.7-flash:generateContent"
    assert headers["x-goog-api-key"] == "fixture-gateway"
    assert b"fixture-gateway" not in body
    data = json.loads(body)
    video, timing = data["contents"][0]["parts"]
    assert video["videoMetadata"] == {"fps": 3}
    assert video["inlineData"]["mimeType"] == "video/mp4"
    assert base64.b64decode(video["inlineData"]["data"]) == VIDEO
    assert json.loads(timing["text"]) == {
        "duration_ms": duration,
        "hook_end_ms": min(3000, duration),
    }
    output = data["generationConfig"]["responseFormat"]["text"]
    assert output["mimeType"] == "APPLICATION_JSON"
    assert set(output["schema"]["required"]) == set(REPORT)
    assert set(output["schema"]["properties"]["shots"]["items"]["required"]) == set(
        REPORT["shots"][0]
    )
    assert usage == {
        "provider": "swanyo",
        "model": "gemini-3.7-flash",
        "request_id": "request-42",
        "vod_task_id": "vod-12",
        "amount_usd": "0.004500",
        "http_status": 200,
        "input_tokens": 12,
        "output_tokens": 8,
        "total_tokens": 21,
    }
    conn.return_value.close.assert_called_once()


def test_file_precedes_environment_and_does_not_leak(transport, monkeypatch, tmp_path):
    conn, _ = transport
    path = tmp_path / "secret"
    monkeypatch.setenv("SWANYO_API_KEY_FILE", str(path))
    for invalid in (None, b"", b"a\nb", b"test" * 513, b"\xff", b"bad key\n"):
        if invalid is not None:
            path.write_bytes(invalid)
            path.chmod(0o600)
        assert not ai.ModelSettings().configured
    path.write_bytes(b"fixture-file\r\n")
    path.chmod(0o644)
    assert not ai.ModelSettings().configured
    path.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(path)
    assert not ai.ModelSettings(swanyo_api_key_file=str(link)).configured
    route = ai.ModelSettings()
    assert route.configured
    ai.analyze(VIDEO, 1000, route)
    assert conn.return_value.request.call_args.args[3]["x-goog-api-key"] == "fixture-file"
    for value in ("fixture-file", "fixture-gateway", str(path)):
        assert value not in route.model_dump_json() and value not in repr(route)


@pytest.mark.parametrize(
    "setting,value",
    [
        ("CREATIVE_PROVIDER", "gemini"),
        ("CREATIVE_ANALYSIS_RESERVE_CENTS", None),
        ("CREATIVE_ANALYSIS_RESERVE_CENTS", "-1"),
        ("CREATIVE_ANALYSIS_RESERVE_CENTS", "1000000001"),
        ("CREATIVE_ANALYSIS_RESERVE_CENTS", "0.5"),
        ("SWANYO_API_KEY", None),
        ("SWANYO_API_KEY", "secret\nheader"),
        ("SWANYO_ANALYSIS_MODEL", "gemini-a?x=1"),
        ("SWANYO_BASE_URL", "https://example.org/v1"),
        ("SWANYO_BASE_URL", "http://model.swanyo.com/v1"),
    ],
)
def test_unauthorized_settings_never_send(transport, monkeypatch, setting, value):
    if value is None:
        monkeypatch.delenv(setting)
    else:
        monkeypatch.setenv(setting, value)
    route = ai.ModelSettings()
    assert not route.configured
    with pytest.raises(ai.CreativeAIError) as error:
        ai.analyze(VIDEO, 1000, route)
    assert not error.value.submitted
    transport[0].assert_not_called()


def test_invalid_video_never_sends(transport, monkeypatch):
    monkeypatch.setattr(ai, "MAX_INLINE_MP4", len(VIDEO))
    for data, duration in [(b"missing", 10), (VIDEO + b"x", 10), (VIDEO, 0), (VIDEO, 300001)]:
        with pytest.raises(ai.CreativeAIError) as error:
            ai.analyze(data, duration, ai.ModelSettings())
        assert not error.value.submitted
    transport[0].assert_not_called()


@pytest.mark.parametrize("status", [307, 429, 500])
def test_http_failure_retains_receipt_without_followup(transport, status):
    conn, response = transport
    response.status = status
    with pytest.raises(ai.CreativeAIError) as error:
        ai.analyze(VIDEO, 1000, ai.ModelSettings())
    assert error.value.submitted and error.value.usage["amount_usd"] == "0.004500"
    assert error.value.usage["http_status"] == status
    assert error.value.usage.get("retry_after_seconds") == (45 if status == 429 else None)
    response.read.assert_not_called()
    conn.return_value.request.assert_called_once()


def test_timeout_is_not_free_or_retried(transport):
    conn, _ = transport
    conn.return_value.request.side_effect = TimeoutError("fixture-gateway")
    with pytest.raises(ai.CreativeAIError) as error:
        ai.analyze(VIDEO, 1000, ai.ModelSettings())
    assert error.value.submitted and error.value.usage.get("amount_usd") is None
    assert "fixture-gateway" not in str(error.value)
    conn.return_value.request.assert_called_once()


@pytest.mark.parametrize(
    "finish,answer",
    [
        ("MAX_TOKENS", json.dumps(REPORT)),
        ("STOP", "### Unknown markdown"),
        ("STOP", json.dumps({**REPORT, "hook": "fixture-gateway"})),
    ],
)
def test_malformed_report_never_resends_or_exposes_key(transport, finish, answer):
    conn, response = transport
    result = envelope(answer, finish)
    result["responseId"] = "fixture-gateway"
    response.read.return_value = json.dumps(result).encode()
    with pytest.raises(ai.CreativeAIError) as error:
        ai.analyze(VIDEO, 1000, ai.ModelSettings())
    assert error.value.submitted and error.value.usage["amount_usd"] == "0.004500"
    assert error.value.usage["total_tokens"] == 21
    assert "fixture-gateway" not in str(error.value) + str(error.value.usage)
    conn.return_value.request.assert_called_once()


def test_unsafe_usage_is_discarded(transport):
    _, response = transport
    result = envelope(json.dumps(REPORT))
    result.update(
        responseId="x" * 129,
        modelVersion="bad\nid",
        usageMetadata={
            "totalTokenCount": False,
            "promptTokenCount": -1,
            "candidatesTokenCount": 2**64,
        },
    )
    response.getheader.side_effect = {
        "X-Vod-Task-Id": "fixture-gateway",
        "X-Swanyo-Amount-USD": "-1",
    }.get
    response.read.return_value = json.dumps(result).encode()
    _, usage = ai.analyze(VIDEO, 1000, ai.ModelSettings())
    assert usage["model"] == "gemini-3.7-flash"
    for field in (
        "request_id",
        "vod_task_id",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "amount_usd",
    ):
        assert usage[field] is None


def test_markdown_success_keeps_billing_and_requires_review(transport, monkeypatch):
    conn, response = transport
    response.read.return_value = json.dumps(envelope("### Example")).encode()
    parser = Mock(return_value={**REPORT, "shots": [{**REPORT["shots"][0], "uncertain": True}]})
    monkeypatch.setattr(ai, "parse_analysis_markdown", parser)
    report, usage = ai.analyze(VIDEO, 1000, ai.ModelSettings())
    parser.assert_called_once_with("### Example")
    assert report["shots"][0]["uncertain"]
    assert usage["report_format"] == "markdown" and usage["amount_usd"] == "0.004500"
    conn.return_value.request.assert_called_once()


def test_reused_preview_secret_refuses_to_send(transport, tmp_path, monkeypatch):
    # Same secret under different mounts.
    for name in ("preview.key", "model.key"):
        file = tmp_path / name
        file.write_bytes(b"x" * 64)
        file.chmod(0o600)
    monkeypatch.setenv("SWANYO_API_KEY_FILE", str(tmp_path / "model.key"))
    route = ai.ModelSettings()
    assert not route.configured
    with pytest.raises(ai.CreativeAIError):
        ai.analyze(VIDEO, 1000, route)
    transport[0].assert_not_called()
