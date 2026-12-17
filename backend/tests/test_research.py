import shutil
import subprocess
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models import AuditEvent

URL = "https://example.org/clip"
NOTE = {
    "start_ms": 0,
    "end_ms": 500,
    "observation": "绿色画面",
    "hypothesis": "可能有助于识别",
    "uncertain": True,
}


def draft(*segments, previous=0):
    return {"previous_version": previous, "request_key": str(uuid4()), "segments": list(segments)}


def test_research_link_without_media(workspace):
    c, owner, guest, _, pid, _ = workspace
    path = f"projects/{pid}/research-items"
    data = {"source_url": URL}
    assert c.post(path, headers=guest, json=data).status_code == 404
    for url in ("file:///tmp/local", "https://user@example.org/clip"):
        assert c.post(path, headers=owner, json={"source_url": url}).status_code == 422
    row = c.post(path, headers=owner, json=data).json()
    assert row["status"] == "waiting_input"
    assert c.post(path, headers=owner, json=data).json() == row
    assert c.get(path + "?waiting_only=true", headers=owner).json() == [row]
    uri = f"research-items/{row['id']}/versions"
    assert c.post(uri, headers=owner, json=draft(NOTE)).status_code == 409
    assert c.get(uri, headers=guest).status_code == 404
    assert c.get(uri, headers=owner).json() == []


@pytest.fixture
def upload(workspace, tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Install FFmpeg and FFprobe for MP4 acceptance")
    c, owner, _, _, pid, _ = workspace

    def send(color="green", *, user=owner, scope="reference_only", url=URL):
        media = tmp_path / f"{color}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color={color}:s=64x64:d=1",
                "-c:v",
                "mpeg4",
                str(media),
            ],
            check=True,
        )
        clip = media.read_bytes()
        data = {
            "project_id": pid,
            "reference_url": url,
            "scope": scope,
            "name": media.name,
            "size_bytes": len(clip),
        }
        ticket = c.post("uploads", headers=user, json=data).json()["id"]
        uri = f"uploads/{ticket}"
        headers = {**user, "Content-Type": "video/mp4"}
        assert c.put(uri + "/content", headers=headers, content=clip).status_code == 204
        asset = c.post(uri + "/complete", headers=user).json()
        assert c.post(uri + "/complete", headers=user).json() == asset
        return asset

    return send


def test_long_encoded_reference_round_trip(workspace, upload):
    c, owner, _, _, pid, _ = workspace
    path = f"projects/{pid}/research-items"
    url = "https://example.org/" + "录" * 240
    # A waiting source must be reusable verbatim in an M1 upload ticket.
    assert c.post(path, headers=owner, json={"source_url": url}).status_code == 422
    assert c.get(path, headers=owner).json() == []
    # Existing M1 uploads may already have a longer percent-encoded URL.
    asset = upload(url=url)
    assert len(asset["reference_url"]) > 2083
    item = c.get(path, headers=owner).json()[0]
    assert item["asset_version_id"] == asset["version_id"]
    for value in (url, asset["reference_url"]):
        data = {"source_url": value, "asset_version_id": asset["version_id"]}
        assert c.post(path, headers=owner, json=data).json() == item


def test_binding_is_project_source_and_scope_specific(workspace, upload):
    c, owner, guest, name, pid, _ = workspace
    path = f"projects/{pid}/research-items"
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.post(path, headers=guest, json={"source_url": URL}).status_code == 403
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"})
    initial = c.post(path, headers=guest, json={"source_url": URL}).json()
    asset = upload(user=guest)
    data = {"source_url": URL, "asset_version_id": asset["version_id"]}
    item = c.post(path, headers=guest, json=data).json()
    assert item["id"] == initial["id"] and item["status"] == "ready_for_annotation"
    assert item["asset_version_id"] == asset["version_id"]
    assert c.get(path + "?waiting_only=true", headers=owner).json() == []
    other = c.post("projects", headers=owner, json={"name": "other", "product": "cup"}).json()["id"]
    assert c.post(f"projects/{other}/research-items", headers=owner, json=data).status_code == 422
    original = upload("red", scope="internal_original")
    for wrong in ({"source_url": URL + "/another"}, {"asset_version_id": original["version_id"]}):
        assert c.post(path, headers=owner, json={**data, **wrong}).status_code == 422
    assert c.get(path, headers=owner).json() == [item]
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.post(path, headers=guest, json=data).status_code == 403
    lookup = path + "?asset_version_id=" + asset["version_id"]
    assert c.get(lookup, headers=guest).json() == [item]


def test_evidence_permissions_and_idempotency(workspace, upload):
    c, owner, guest, name, pid, session = workspace
    asset = upload()
    item = c.get(f"projects/{pid}/research-items", headers=owner).json()[0]
    uri = f"research-items/{item['id']}/versions"
    grant = f"projects/{pid}/members"
    note = draft(NOTE)
    assert c.post(uri, headers=guest, json=note).status_code == 404
    c.put(grant, headers=owner, json={"username": name, "role": "member"})
    assert c.post(uri, headers=guest, json=note).status_code == 403
    v1 = c.post(uri, headers=owner, json=note).json()
    assert v1["segments"] == [NOTE] and v1["version"] == 1
    assert c.get(uri, headers=guest).json() == [v1]
    c.put(grant, headers=owner, json={"username": name, "role": "editor"})
    assert c.post(uri, headers=guest, json=note).status_code == 409
    assert c.post(uri, headers=owner, json=draft(NOTE)).status_code == 409
    updated = draft({**NOTE, "uncertain": False}, previous=1)
    wrong = {**updated, "request_key": note["request_key"]}
    assert c.post(uri, headers=owner, json=wrong).status_code == 409
    v2 = c.post(uri, headers=guest, json=updated).json()
    assert v2["version"] == 2 and v2["asset_version_id"] == asset["version_id"]
    assert v2["actor_id"] != v1["actor_id"]
    assert c.post(uri, headers=owner, json=note).json() == v1
    assert c.get(uri, headers=guest).json() == [v2, v1]
    assert c.get(uri + "?limit=1&offset=1", headers=owner).json() == [v1]
    assert c.get(uri + "?before_version=2", headers=owner).json() == [v1]
    with session() as db:
        events = db.scalars(
            select(AuditEvent).where(
                AuditEvent.project_id == UUID(pid), AuditEvent.action == "research.annotated"
            )
        ).all()
        assert len(events) == 2 and {str(e.target_id) for e in events} == {v1["id"], v2["id"]}
    assert c.delete(grant + "/" + name, headers=owner).status_code == 204
    assert c.get(uri, headers=guest).status_code == 404
    assert c.post(uri, headers=guest, json=updated).status_code == 404


def test_segment_boundaries_and_replacement_history(workspace, upload):
    c, owner, _, _, pid, _ = workspace
    path = f"projects/{pid}/research-items"
    first = upload()
    item = c.get(path, headers=owner).json()[0]
    uri = f"research-items/{item['id']}/versions"
    last = {**NOTE, "start_ms": 500, "end_ms": 1000}
    for invalid in (
        [],
        [NOTE, NOTE],
        [last, NOTE],
        [{**NOTE, "end_ms": 1001}],
        [{**NOTE, "start_ms": 500}],
        [{**NOTE, "observation": " "}],
        [NOTE] * 101,
    ):
        assert c.post(uri, headers=owner, json=draft(*invalid)).status_code == 422
    v1 = c.post(uri, headers=owner, json=draft(NOTE, last)).json()
    assert v1["asset_version_id"] == first["version_id"]
    second = upload("blue")
    rows = c.get(path, headers=owner).json()
    assert len(rows) == 2
    new = next(row for row in rows if row["asset_version_id"] == second["version_id"])
    assert new["id"] != item["id"] and new["source_url"] == item["source_url"]
    assert c.get(f"research-items/{new['id']}/versions", headers=owner).json() == []
    assert c.get(uri, headers=owner).json() == [v1]
