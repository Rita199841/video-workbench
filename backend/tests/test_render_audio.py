"""Exercise the authenticated audio handoff with generated PCM and a local render double."""

import hashlib
import io
import json
import struct
import wave
from uuid import UUID, uuid4

import pytest
from test_render_reviews import event, post
from test_renders import analysis as analysis
from test_renders import draft as draft
from test_renders import locked as locked
from test_renders import setup_story as setup_story
from test_renders import story as story
from test_renders import upload as upload

from app.integrations.hypit_audio import AudioPlan


def _wav(period, ms=1000):
    output = io.BytesIO()
    cycle = struct.pack("<h", -5000) * period + struct.pack("<h", 5000) * period
    size = ms * 96  # 48 mono samples per millisecond, two bytes per sample.
    with wave.open(output, "wb") as track:
        track.setparams((1, 2, 48000, ms * 48, "NONE", "not compressed"))
        track.writeframes((cycle * (size // len(cycle) + 1))[:size])
    return output.getvalue()


def _send(client, user, draft, raw, kind="narration", **params):
    url, version, *_ = draft
    return client.post(
        f"{url}/audio/{kind}",
        headers={**user, "Content-Type": "audio/wav"},
        params={
            "script_version_id": version["id"],
            "sha256": hashlib.sha256(raw).hexdigest(),
            **params,
        },
        content=raw,
    )


def test_upload_requires_locked_script_and_editor(workspace, draft):
    c, owner, guest, name, pid, _ = workspace
    raw = _wav(60)
    assert _send(c, {}, draft, raw).status_code == 401
    assert _send(c, guest, draft, raw).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert _send(c, guest, draft, raw).status_code == 403
    assert _send(c, owner, draft, raw).status_code == 409


def _with_metadata(wav):
    junk = b"JUNK" + struct.pack("<I", 8) + b"metadata"
    return b"RIFF" + struct.pack("<I", len(wav) - 8 + len(junk)) + wav[8:] + junk


def test_upload_checks_version_digest_and_wav_limits(workspace, draft, locked):
    c, owner, *_ = workspace
    wav = _wav(48)
    assert _send(c, owner, draft, wav, script_version_id=str(uuid4())).status_code == 409
    assert _send(c, owner, draft, wav, sha256="0" * 64).status_code == 422
    assert _send(c, owner, draft, b"invalid").status_code == 422
    broken = b"RIFF" + struct.pack("<I", 12) + b"WAVEJUNK" + struct.pack("<I", 65536)
    assert _send(c, owner, draft, broken).status_code == 422
    assert _send(c, owner, draft, b"x" * 6_000_001).status_code == 413
    for offset, fmt, value in [(34, "H", 12), (32, "H", 1), (28, "I", 48000), (40, "I", 96001)]:
        altered = bytearray(wav)
        struct.pack_into("<" + fmt, altered, offset, value)
        assert _send(c, owner, draft, bytes(altered)).status_code == 422
    assert _send(c, owner, draft, wav + b"metadata").status_code == 422
    # WAVE_FORMAT_EXTENSIBLE carries both container bits and valid bits.
    extended = bytearray(
        wav[:36]
        + struct.pack("<HHI", 22, 16, 4)
        + bytes.fromhex("0100000000001000800000aa00389b71")
        + wav[36:]
    )
    struct.pack_into("<I", extended, 4, len(extended) - 8)
    struct.pack_into("<IH", extended, 16, 40, 0xFFFE)
    assert _send(c, owner, draft, bytes(extended)).status_code == 200
    struct.pack_into("<H", extended, 38, 12)
    assert _send(c, owner, draft, bytes(extended)).status_code == 422
    for ms in (999, 1001):
        assert _send(c, owner, draft, _wav(48, ms)).status_code == 422
    assert not locked[2]


@pytest.fixture
def voiced(workspace, locked, draft):
    c, owner, *_ = workspace
    path, data, _, renderer, _ = locked
    stems = {"narration": _wav(60), "score": _wav(96)}
    track = {
        "rights_confirmed": True,
        "words": [
            {"shot_number": 1, "start_ms": 0, "end_ms": 400, "text": "随身"},
            {"shot_number": 1, "start_ms": 500, "end_ms": 950, "text": "带走"},
        ],
    }
    for kind, raw in stems.items():
        result = _send(c, owner, draft, raw, kind)
        assert result.status_code == 200, result.text
        digest = hashlib.sha256(raw).hexdigest()
        assert result.json()["sha256"] == digest
        track[kind] = {"sha256": digest, "evidence": f"offline-proof-{kind}"}

    original = renderer.side_effect

    def render(directory, shots, clips, *, soundtrack):
        plan, voice, music = soundtrack
        assert isinstance(plan, AudioPlan)
        assert plan.validate_timeline(shots) == 1000
        expected = _wav(40) if shots[0]["subtitle"] == "随身携带" else stems["narration"]
        assert voice.read_bytes() == expected and music.read_bytes() == stems["score"]
        assert plan.narration.sha256 == hashlib.sha256(expected).hexdigest()
        assert plan.score.sha256 == track["score"]["sha256"]
        outputs = original(directory, shots, clips)
        receipt = directory / "delivery.json"
        checks = json.loads(receipt.read_text())
        checks.update(spec="hypit-voiced@1", word_count=len(plan.words))
        receipt.write_text(json.dumps(checks))
        return outputs

    renderer.side_effect = render
    return path, {**data, "soundtrack": track}


def test_preflight_rejects_missing_rights_unowned_and_invalid_cues(workspace, voiced, locked):
    c, owner, guest, name, pid, _ = workspace
    path, data = voiced
    track = data["soundtrack"]
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"})
    post(c, guest, path, data, 409)  # Another editor's upload is not ours to claim.
    first, second = track["words"]
    for change in [
        {"rights_confirmed": False},
        {"rights_confirmed": 1},
        {"score": {**track["score"], "evidence": " "}},
        {"score": track["narration"]},
        {"words": [first, {**second, "start_ms": 399}]},
        {"words": [first, {**second, "text": "其他"}]},
    ]:
        post(c, owner, path, {**data, "soundtrack": {**track, **change}}, 422)
    assert c.get(path, headers=owner).json()["runs"] == locked[2] == []


def test_voiced_worker_history_and_idempotency(workspace, voiced, locked):
    c, owner, *_ = workspace
    path, data = voiced
    _, silent, queue, renderer, execute = locked
    run = post(c, owner, path, data, 202)
    assert run["audio_mode"] == "voiced" and run["word_count"] == 2
    assert post(c, owner, path, data, 202) == run
    result = execute(run["id"])
    assert result["review_status"] == "waiting_review"
    assert result["audio_mode"] == "voiced" and result["word_count"] == 2
    assert "offline-proof" not in json.dumps(result)
    assert c.get(path, headers=owner).json()["runs"] == [result]
    assert post(c, owner, path, data, 202) == result
    post(c, owner, path, silent, 409)
    track = data["soundtrack"]
    changed = {**track, "score": {**track["score"], "evidence": "other-proof"}}
    post(c, owner, path, {**data, "soundtrack": changed}, 409)
    assert queue == [UUID(run["id"])]
    renderer.assert_called_once()


def test_voiced_revision_needs_updated_audio_plan(workspace, voiced, locked, draft):
    c, owner, *_ = workspace
    path, data = voiced
    _, _, queue, _, execute = locked
    first = execute(post(c, owner, path, data, 202)["id"])
    assert first["status"] == "waiting_review"
    base = f"renders/{first['id']}"
    sheet = post(c, owner, base + "/review", event(first, at_ms=200))
    post(c, owner, f"reviews?rid={first['id']}", event(first, "changes_requested"))
    repair = {
        "request_key": str(uuid4()),
        "confirmed": True,
        "output_version_id": first["output_version_id"],
        "asset_version_id": sheet["shots"][0]["asset_version_id"],
        "comment_id": sheet["events"][0]["id"],
        "subtitle": "随身携带",
    }
    route = base + "/revisions"
    post(c, owner, route, repair, 422)
    track = data["soundtrack"]
    post(c, owner, route, {**repair, "soundtrack": track}, 422)
    assert len(queue) == 1
    first_word, last_word = track["words"]
    upload_result = _send(c, owner, draft, _wav(40))
    assert upload_result.status_code == 200
    repair["soundtrack"] = {
        **track,
        "narration": {**upload_result.json(), "evidence": "offline-proof-revision"},
        "words": [first_word, {**last_word, "text": "携带"}],
    }
    stale = {**repair["soundtrack"], "narration": track["narration"]}
    post(c, owner, route, {**repair, "soundtrack": stale}, 422)
    renamed = _send(c, owner, draft, _with_metadata(_wav(60)))
    assert renamed.status_code == 200
    stale["narration"] = {**renamed.json(), "evidence": "same samples"}
    post(c, owner, route, {**repair, "soundtrack": stale}, 422)
    new_score = _send(c, owner, draft, _wav(70), "score")
    changed = {**repair["soundtrack"], "score": {**new_score.json(), "evidence": "new"}}
    post(c, owner, route, {**repair, "soundtrack": changed}, 422)
    second = execute(post(c, owner, route, repair, 202)["id"])
    assert second["review_status"] == "waiting_review" and second["audio_mode"] == "voiced"
    assert locked[3].call_args.args[1][0]["voiceover"] == repair["subtitle"]
    actual = c.get(f"renders/{second['id']}/review", headers=owner).json()["shots"]
    assert actual[0]["voiceover"] == repair["subtitle"]
    assert sheet["shots"][0]["voiceover"] == ""
    assert second["parent_render_id"] == first["id"]
    assert second["output_version_id"] != first["output_version_id"]
    assert c.get(base + "/review", headers=owner).json()["shots"] == sheet["shots"]


def test_worker_rejects_changed_stem_before_render(workspace, voiced, locked, tmp_path):
    c, owner, *_ = workspace
    path, data = voiced
    run = post(c, owner, path, data, 202)
    digest = data["soundtrack"]["score"]["sha256"]
    (file,) = (tmp_path / "files").rglob(f"{digest}.wav")
    file.write_bytes(_wav(80))
    result = locked[-1](run["id"])
    assert result["status"] == "failed" and result["output_version_id"] is None
    locked[3].assert_not_called()


def test_worker_rejects_silent_receipt_for_voiced_render(workspace, voiced, locked):
    c, owner, *_ = workspace
    path, data = voiced
    run = post(c, owner, path, data, 202)
    renderer = locked[3]
    render = renderer.side_effect

    def lose_receipt(directory, *args, **kwargs):
        outputs = render(directory, *args, **kwargs)
        receipt = directory / "delivery.json"
        checks = json.loads(receipt.read_text())
        checks.pop("spec")
        receipt.write_text(json.dumps(checks))
        return outputs

    renderer.side_effect = lose_receipt
    result = locked[-1](run["id"])
    assert result["status"] == "failed" and result["output_version_id"] is None
    renderer.assert_called_once()


def test_revision_preserves_unselected_voice_and_cues(tmp_path):
    from types import SimpleNamespace

    from app.harness import render_audio
    from app.integrations.storage import LocalStorage

    raw = _wav(60)
    sha = hashlib.sha256(raw).hexdigest()
    actor, project, version = uuid4(), uuid4(), uuid4()
    words = [
        {"shot_number": 1, "start_ms": 0, "end_ms": 400, "text": "Blue"},
        {"shot_number": 2, "start_ms": 500, "end_ms": 900, "text": "nowhere"},
    ]
    inputs = {
        "narration": {"sha256": sha, "evidence": "fixture-voice"},
        "score": {"sha256": "a" * 64, "evidence": "fixture-score"},
        "rights_confirmed": True,
        "words": words,
    }
    shots = [{"duration_ms": 500, "subtitle": w["text"]} for w in words]
    base = SimpleNamespace(
        inputs={"soundtrack": inputs, "shots": shots},
        project_id=project,
        script_version_id=version,
        actor_id=actor,
        duration_ms=1000,
    )
    store = LocalStorage(tmp_path)
    store.put(render_audio._key(project, version, actor, "narration", sha), io.BytesIO(raw))
    edited = [shots[0], {**shots[1], "subtitle": "now here"}]
    restored = render_audio.decode_pcm(raw, sha, 1000)
    updated = [
        words[0],
        {**words[1], "end_ms": 700, "text": "now"},
        {**words[1], "start_ms": 700, "text": "here"},
    ]

    def verify(cues):
        plan = render_audio.Soundtrack.model_validate({**inputs, "words": cues}).plan(version)
        render_audio._check_revision(store, base, edited, plan, restored)

    with pytest.raises(ValueError, match="台词"):
        verify(updated)
    # Replacing audio only outside the changed word cannot satisfy a retake.
    restored[47000] *= -1
    with pytest.raises(ValueError, match="台词"):
        verify(updated)
    restored[25000] *= -1
    verify(updated)
    with pytest.raises(ValueError, match="时间码"):
        verify([{**updated[0], "end_ms": 390}, *updated[1:]])
    restored[100] *= -1
    with pytest.raises(ValueError, match="采样"):
        verify(updated)


@pytest.mark.parametrize(
    "old,new",
    [
        ("Red 2.5 kg", "Blue 25 kg."),
        ("1.5L", "15L"),
        ("20%", "20"),
        ("+2", "-2"),
        ("we'll", "well"),
        ("$4.99", "$499"),
    ],
)
def test_voice_change_requires_pcm_inside_the_actual_shot(tmp_path, old, new):
    from types import SimpleNamespace

    from app.harness import render_audio
    from app.integrations.storage import LocalStorage

    raw = _wav(60)
    sha = hashlib.sha256(raw).hexdigest()
    actor, project, version = uuid4(), uuid4(), uuid4()

    def timeline(text):
        return [
            {"shot_number": 1, "start_ms": i * 150, "end_ms": i * 150 + 140, "text": token}
            for i, token in enumerate(text.split())
        ] + [{"shot_number": 2, "start_ms": 520, "end_ms": 950, "text": "today"}]

    words = timeline(old)
    inputs = {
        "narration": {"sha256": sha, "evidence": "fixture-voice"},
        "score": {"sha256": "a" * 64, "evidence": "fixture-score"},
        "rights_confirmed": True,
        "words": words,
    }
    shots = [{"duration_ms": 510, "subtitle": old}, {"duration_ms": 490, "subtitle": "today"}]
    base = SimpleNamespace(
        inputs={"soundtrack": inputs, "shots": shots},
        project_id=project,
        script_version_id=version,
        actor_id=actor,
        duration_ms=1000,
    )
    store = LocalStorage(tmp_path)
    store.put(render_audio._key(project, version, actor, "narration", sha), io.BytesIO(raw))
    pcm = render_audio.decode_pcm(raw, sha, 1000)

    def check(text):
        edited = [dict(shots[0], subtitle=text), shots[1]]
        cues = timeline(text)
        plan = render_audio.Soundtrack.model_validate(dict(inputs, words=cues)).plan(version)
        plan.validate_timeline(edited)
        render_audio._check_revision(store, base, edited, plan, pcm)

    check(old + ".")
    with pytest.raises(ValueError, match="台词"):
        check(new)
    # 510 ms quantizes to frame 15. The sample at 501 ms belongs to shot two.
    pcm[501 * 48] *= -1
    with pytest.raises(ValueError, match="采样"):
        check(new)
    pcm[501 * 48] *= -1
    pcm[48] *= -1
    if old == "Red 2.5 kg":
        # The new colour cannot mask an unchanged spoken weight. The final
        # punctuation alone does not require a third word to be re-recorded.
        with pytest.raises(ValueError, match="台词"):
            check(new)
        pcm[151 * 48] *= -1
    check(new)
