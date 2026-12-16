"""Offline coverage of the script-only Swanyo boundary."""

import json
import os
from unittest.mock import Mock

import pytest

from app.integrations import storyboard as provider
from app.integrations.media_signing import MediaSettings

KEY = "fixture-storyboard-only"
MODEL = "gpt-6.2-astra"
BRIEF = {
    "product": "lamp",
    "audience": "Readers",
    "language": "en",
    "duration_sec": 3,
    "claims": ["Foldable"],
    "forbidden": ["Free"],
    "content_format": "demo",
    "aspect_ratio": "9:16",
}
ANALYSIS = {
    "hook": "PRIVATE",
    "shots": [
        {"start_ms": 0, "end_ms": 1500, "purpose": "开场 PRIVATE", "dialogue": "PRIVATE"},
        {"start_ms": 1500, "end_ms": 3000, "purpose": "PRIVATE", "subtitle": "PRIVATE"},
    ],
}
CLIP = {
    "version_id": "11000000-0000-4000-8000-000000000001",
    "name": "desk.mp4",
    "duration_ms": 3000,
}
PLAN = {
    "shots": [
        {
            "reference_shot": 1,
            "duration_ms": 3000,
            "purpose": "Opening",
            "visual": "Show the lamp folding",
            "voiceover": "",
            "subtitle": "Fold and go",
            "asset_version_id": CLIP["version_id"],
            "claims": ["Foldable"],
            "acceptance_notes": "Show both joints",
        }
    ]
}


def envelope():
    return {
        "status": "completed",
        "id": "test-run",
        "model": MODEL,
        "usage": {"input_tokens": 11, "output_tokens": 6, "total_tokens": 17},
        "output": [
            {"type": "reasoning", "summary": "PRIVATE"},
            {"type": "message", "content": [{"type": "output_text", "text": json.dumps(PLAN)}]},
        ],
    }


@pytest.fixture(autouse=True)
def transport(monkeypatch, tmp_path):
    monkeypatch.setitem(provider.ScriptSettings.model_config, "env_file", None)
    monkeypatch.setitem(MediaSettings.model_config, "env_file", None)
    for key in tuple(os.environ):
        if key.upper().startswith(("SWANYO_", "CREATIVE_", "TRACK_B_MEDIA_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("TRACK_B_MEDIA_SIGNING_KEY_FILE", str(tmp_path / "unused.key"))
    monkeypatch.setenv("SWANYO_API_KEY", KEY)
    monkeypatch.setenv("CREATIVE_SCRIPT_RESERVE_CENTS", "25")
    conn = Mock()
    monkeypatch.setattr(provider, "HTTPSConnection", conn)
    response = conn.return_value.getresponse.return_value
    response.getheader.side_effect = {
        "X-Swanyo-Amount-USD": "0.004500",
        "X-Vod-Task-Id": "test-id",
        "Retry-After": "55",
    }.get
    response.status = 200
    response.read.return_value = json.dumps(envelope()).encode()
    return conn, response


def invoke():
    return provider.generate(BRIEF, ANALYSIS, [CLIP], provider.ScriptSettings())


def test_only_authorized_structure_and_metadata(transport):
    conn, _ = transport
    settings = provider.ScriptSettings()
    assert settings.name == MODEL and settings.configured and settings.reserve_cents == 25
    clip = dict(CLIP, project_id="PRIVATE", url="https://example.org/PRIVATE", media=b"PRIVATE")
    board, usage = provider.generate(dict(BRIEF, notes="PRIVATE"), ANALYSIS, [clip], settings)
    assert board == PLAN
    conn.assert_called_once_with("model.swanyo.com", timeout=120)
    request = conn.return_value.request
    request.assert_called_once()
    method, path, raw, headers = request.call_args.args
    assert method == "POST" and path == "/v1/responses"
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert b"PRIVATE" not in raw and KEY.encode() not in raw
    body = json.loads(raw)
    assert body["model"] == MODEL and body["store"] is body["stream"] is False
    data = json.loads(body["input"])
    assert data["assets"] == [CLIP] and data["target_ms"] == 3000
    assert data["structure"] == [
        {"reference_shot": 1, "start_ms": 0, "end_ms": 1500, "purpose": "hook"},
        {"reference_shot": 2, "start_ms": 1500, "end_ms": 3000, "purpose": "unknown"},
    ]
    fmt = body["text"]["format"]
    assert fmt["strict"] is True and fmt["type"] == "json_schema"
    shot = fmt["schema"]["properties"]["shots"]["items"]
    assert set(shot["required"]) == set(PLAN["shots"][0])
    assert shot["properties"]["asset_version_id"]["enum"] == [CLIP["version_id"]]
    assert shot["properties"]["claims"]["items"]["enum"] == BRIEF["claims"]
    assert usage == {
        "model": MODEL,
        "provider": "swanyo",
        "http_status": 200,
        "request_id": "test-run",
        "input_tokens": 11,
        "output_tokens": 6,
        "total_tokens": 17,
        "vod_task_id": "test-id",
        "amount_usd": "0.004500",
    }
    conn.return_value.close.assert_called_once()


@pytest.mark.parametrize(
    "settings",
    [
        {"CREATIVE_SCRIPT_RESERVE_CENTS": None, "CREATIVE_ANALYSIS_RESERVE_CENTS": "100"},
        {"CREATIVE_SCRIPT_RESERVE_CENTS": "12.34"},
        {"SWANYO_SCRIPT_MODEL": "gemini-3.7-flash"},
        {"SWANYO_BASE_URL": "http://model.swanyo.com/v1"},
        {"SWANYO_API_KEY_FILE": "missing"},
        {"SWANYO_API_KEY": None},
        {"CREATIVE_PROVIDER": "other"},
    ],
)
def test_disabled(transport, monkeypatch, settings):
    for k, v in settings.items():
        if v is None:
            monkeypatch.delenv(k)
        else:
            monkeypatch.setenv(k, v)
    assert not provider.ScriptSettings().configured
    with pytest.raises(provider.CreativeAIError) as error:
        invoke()
    assert not error.value.submitted
    transport[0].assert_not_called()


@pytest.mark.parametrize(
    "data",
    [
        (BRIEF, ANALYSIS, []),
        (BRIEF, {"shots": []}, [CLIP]),
        (dict(BRIEF, claims=[]), ANALYSIS, [CLIP]),
        (dict(BRIEF, audience="https://example.org/test"), ANALYSIS, [CLIP]),
        (dict(BRIEF, audience=KEY), ANALYSIS, [CLIP]),
        (BRIEF, {"shots": [dict(ANALYSIS["shots"][0], start_ms=False)]}, [CLIP]),
    ],
)
def test_invalid_input_is_not_sent(transport, data):
    with pytest.raises(provider.CreativeAIError) as error:
        provider.generate(*data, provider.ScriptSettings())
    assert not error.value.submitted
    transport[0].assert_not_called()


@pytest.mark.parametrize("status", [307, 429, 500])
def test_no_redirect_or_retry(transport, status):
    conn, response = transport
    response.status = status
    with pytest.raises(provider.CreativeAIError) as error:
        invoke()
    assert error.value.submitted and error.value.usage["http_status"] == status
    assert error.value.usage["amount_usd"] == "0.004500"
    if status == 429:
        assert error.value.usage["retry_after_seconds"] == 55
    conn.return_value.request.assert_called_once()
    response.read.assert_not_called()


@pytest.mark.parametrize("failure", ["timeout", "oversize", "invalid", "incomplete", "echo"])
def test_uncertain_results_are_sanitized(transport, failure):
    conn, response = transport
    response.getheader.side_effect = lambda name: KEY
    if failure == "timeout":
        response.read.side_effect = TimeoutError(KEY)
    elif failure == "oversize":
        response.read.return_value = b" " * (1024 * 1024) + json.dumps(envelope()).encode()
    elif failure == "invalid":
        response.read.return_value = KEY.encode()
    else:
        result = envelope()
        result["id"] = KEY
        if failure == "incomplete":
            result["status"] = "incomplete"
        else:
            result["output"][1]["content"][0]["text"] = json.dumps({"shots": [KEY]})
        response.read.return_value = json.dumps(result).encode()
    with pytest.raises(provider.CreativeAIError) as error:
        invoke()
    assert error.value.submitted
    assert KEY not in str(error.value) + repr(error.value.usage)
    conn.return_value.request.assert_called_once()
    conn.return_value.close.assert_called_once()
