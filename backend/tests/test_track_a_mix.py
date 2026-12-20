"""Exercise A-line G1, the real local worker and private preview on generated MP4s."""

from datetime import timedelta
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from test_research import upload as upload
from test_track_a_flow import stock
from test_track_a_flow import track as track

from app.assets import storage
from app.harness import track_a_mix
from app.main import app
from app.models import AssetVersion, TrackAMix, now


@pytest.fixture
def plan(workspace, track, upload, monkeypatch):
    c, owner, _, _, pid, session = workspace
    config = c.get(f"projects/{pid}", headers=owner).json()["pack_config"]
    c.patch(
        f"projects/{pid}",
        headers=owner,
        json={"pack_config": config | {"category_fallback_map": {"CTA": ["SET"]}}},
    ).raise_for_status()
    check, data = track
    red = upload("red", scope="internal_original", url=None)["version_id"]
    blue = upload("blue", scope="licensed_editable", url=None)["version_id"]
    data["inventory"] = [stock(red), stock(blue, "SET")]
    data["segments"].append(
        {
            **data["segments"][0],
            "start_ms": 400,
            "text": "Pick a spot.",
            "role": "CTA",
            "category_code": "CTA",
        }
    )
    run = c.post(check, headers=owner, json=data).json()
    assert run["code"] == 0 and run["segments"][1]["substitute"] == "SET"
    body = {
        "request_key": str(uuid4()),
        "previous_mix_id": None,
        "shots": [
            {"slot": 1, "asset_version_id": red, "start_ms": 100},
            {"slot": 2, "asset_version_id": blue, "start_ms": 0},
        ],
        "audio_version_id": None,
        "audio_rights": None,
        "confirmed": True,
    }
    queue = []
    monkeypatch.setattr(track_a_mix, "enqueue", queue.append)
    path = f"track-a/{run['id']}/mixes"

    def execute(mix_id):
        with session() as db:
            track_a_mix.execute(db, app.dependency_overrides[storage](), UUID(mix_id))
        items = c.get(path, headers=owner).json()["items"]
        return next(item for item in items if item["id"] == mix_id)

    return run["id"], path, body, queue, execute


@pytest.fixture
def routed(workspace, track, plan):
    c, owner, *_ = workspace
    check, _ = track
    rid, path, body, queue, execute = plan
    chosen = c.post(f"{check}/{rid}/route", headers=owner, json={"route": "A"})
    assert chosen.json()["route"] == "A"
    return path, body, queue, execute


def test_only_the_latest_a_route_can_start_a_mix(workspace, track, plan):
    c, owner, *_ = workspace
    check, data = track
    rid, path, body, queue, _ = plan
    assert c.post(path, headers=owner, json=body).status_code == 409
    c.post(f"{check}/{rid}/route", headers=owner, json={"route": "A"}).raise_for_status()
    retry = {**data, "request_key": str(uuid4()), "previous_run_id": rid}
    new_id = c.post(check, headers=owner, json=retry).json()["id"]
    assert c.post(path, headers=owner, json=body).status_code == 409
    c.post(f"{check}/{new_id}/route", headers=owner, json={"route": "B"}).raise_for_status()
    assert c.post(f"track-a/{new_id}/mixes", headers=owner, json=body).status_code == 409
    assert not queue


def test_g1_validates_every_shot_and_authorized_audio(workspace, routed, track, upload):
    c, owner, *_ = workspace
    path, body, queue, _ = routed
    first, second = body["shots"]
    ref = track[1]["asset_version_id"]
    omitted = upload("yellow", scope="internal_original", url=None)["version_id"]
    # A 400 ms shot needs at least 300 ms. An in-point of 701 leaves just 299.
    for invalid in (
        {"confirmed": False},
        {"confirmed": 1},
        {"shots": [first]},
        {"shots": [first, first]},
        {"shots": [{**first, "asset_version_id": ref}, second]},
        {"shots": [{**first, "asset_version_id": omitted}, second]},
        {"shots": [{**first, "asset_version_id": second["asset_version_id"]}, second]},
        {"shots": [{**first, "start_ms": 701}, second]},
        {"shots": [{**first, "start_ms": -1}, second]},
        {"shots": [{**first, "frames": 1}, second]},
        {"audio_version_id": first["asset_version_id"], "audio_rights": " "},
        {"audio_version_id": ref, "audio_rights": "test"},
        {"audio_version_id": omitted, "audio_rights": "test"},
        {"audio_rights": "test"},
    ):
        response = c.post(path, headers=owner, json={**body, **invalid})
        assert response.status_code == 422, (invalid, response.text)
    assert c.get(path, headers=owner).json()["items"] == queue == []


def test_real_mix_is_idempotent_versioned_and_private(workspace, routed):
    c, owner, guest, name, pid, _ = workspace
    path, body, queue, execute = routed
    initial = c.get(path, headers=owner).json()
    assert initial["latest_id"] is None and initial["can_start"]
    segments = initial["segments"]
    assert [s["category_code"] for s in segments] == ["SCN", "SET"]
    assert [s["frames"] for s in segments] == [12, 18]
    assert [s["candidates"] for s in segments] == [[s["asset_version_id"]] for s in body["shots"]]
    accepted = c.post(path, headers=owner, json=body)
    assert accepted.status_code == 202, accepted.text
    queued = accepted.json()
    mid = queued["id"]
    assert queued["status"] == "queued" and queued["version"] == 1
    assert c.post(path, headers=owner, json=body).json()["id"] == mid
    next_body = {**body, "request_key": str(uuid4()), "previous_mix_id": mid}
    assert c.post(path, headers=owner, json=next_body).status_code == 409
    changed = [{**body["shots"][0], "start_ms": 0}, body["shots"][1]]
    assert c.post(path, headers=owner, json={**body, "shots": changed}).status_code == 409
    assert queue == [UUID(mid)]
    video = f"track-a/mixes/{mid}/video"
    assert c.get(video, headers=owner).status_code == 409
    result = execute(mid)
    assert result["status"] == "waiting_review" and result["output_version_id"]
    assert result["frame_count"] == 30 and result["actual_frames"] == [12, 18]
    assert [s["frames"] for s in result["shots"]] == result["actual_frames"]
    assert result["shots"][0]["start_ms"] == 100 and result["audio_version_id"] is None
    assert execute(mid) == result
    assert c.post(path, headers=owner, json=body).json()["id"] == mid
    assert queue == [UUID(mid)]

    for url in [video, path]:
        assert c.get(url).status_code == 401
        assert c.get(url, headers=guest).status_code == 404
    assert c.post(path, headers=guest, json=next_body).status_code == 404
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "member"}).raise_for_status()
    assert c.post(path, headers=guest, json=next_body).status_code == 403
    assert c.get(path, headers=guest).json()["latest_id"] == mid
    preview = c.get(video, headers=guest)
    assert preview.status_code == 200 and preview.content[4:8] == b"ftyp"
    assert result["mp4_size"] == len(preview.content)
    assert result["mp4_sha256"] == sha256(preview.content).hexdigest()
    assert "no-store" in preview.headers["cache-control"]
    part = c.get(video, headers={**guest, "Range": "bytes=0-31"})
    assert part.status_code == 206 and part.content == preview.content[:32]
    c.delete(f"{members}/{name}", headers=owner).raise_for_status()
    assert c.get(video, headers=guest).status_code == 404

    stale = {**next_body, "previous_mix_id": None}
    assert c.post(path, headers=owner, json=stale).status_code == 409
    second = c.post(path, headers=owner, json={**next_body, "shots": changed}).json()
    assert second["version"] == 2 and queue == [UUID(mid), UUID(second["id"])]
    updated = execute(second["id"])
    assert updated["status"] == "waiting_review"
    assert updated["output_version_id"] != result["output_version_id"]
    assert c.get(path, headers=owner).json()["items"] == [updated, result]
    assert c.get(video, headers=owner).content == preview.content


def test_recheck_keeps_history_and_does_not_change_queued_cut(workspace, track, routed, tmp_path):
    c, owner, guest, _, pid, _ = workspace
    check, data = track
    path, body, _, execute = routed
    first = c.post(path, headers=owner, json=body).json()
    old_id = first["run_id"]
    retry = {**data, "request_key": str(uuid4()), "previous_run_id": old_id, "inventory": []}
    new = c.post(check, headers=owner, json=retry).json()
    assert new["previous_a_run_id"] == old_id and new["code"] == 3
    assert c.get(f"{check}/{old_id}", headers=owner).json()["route"] == "A"
    assert c.get(f"{check}/{old_id}", headers=guest).status_code == 404
    assert c.get(path, headers=owner).json()["can_start"] is False
    completed = execute(first["id"])
    assert completed["status"] == "waiting_review"
    oid = completed["output_version_id"]
    file = tmp_path / "files" / "projects" / pid / "track-a" / oid / "preview.mp4"
    content = file.read_bytes()
    file.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    url = f"track-a/mixes/{first['id']}/video"
    assert c.get(url, headers={**owner, "Range": "bytes=0-15"}).status_code == 409


def test_recovery_only_redispatches_unclaimed_jobs(workspace, routed):
    c, owner, _, _, _, session = workspace
    path, body, _, _ = routed
    mid = UUID(c.post(path, headers=owner, json=body).json()["id"])
    with session() as db:
        row = db.get_one(TrackAMix, mid)
        row.created_at = now() - timedelta(minutes=2)
        assert track_a_mix.recover(db) == [mid]
        row.status, row.started_at = "running", now() - timedelta(hours=1)
        assert track_a_mix.recover(db) == []
        assert row.status == "failed" and row.error and not row.output_version_id


@pytest.mark.parametrize("cause", ["modified_bytes", "no_audio", "editor_removed"])
def test_worker_failure_cannot_produce_a_preview(workspace, routed, tmp_path, cause):
    c, owner, guest, name, pid, session = workspace
    path, body, queue, execute = routed
    clip = body["shots"][0]["asset_version_id"]
    if cause == "no_audio":
        body.update(audio_version_id=clip, audio_rights="Synthetic test clip")
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "editor"}).raise_for_status()
    mid = c.post(path, headers=guest, json=body).json()["id"]
    if cause == "editor_removed":
        c.delete(f"{members}/{name}", headers=owner).raise_for_status()
    elif cause == "modified_bytes":
        with session() as db:
            version = db.get_one(AssetVersion, UUID(clip))
            file = tmp_path / "files" / version.storage_key
            content = file.read_bytes()
            file.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))
    failed = execute(mid)
    assert failed["status"] == "failed" and failed["error"]
    assert failed["output_version_id"] is None
    assert c.get(f"track-a/mixes/{mid}/video", headers=owner).status_code == 409
    assert execute(mid) == failed and queue == [UUID(mid)]
