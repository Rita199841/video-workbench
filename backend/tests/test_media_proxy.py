"""Exercise the API, Celery task, real FFmpeg, private storage and signed web playback."""

import hashlib
import subprocess
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from test_signed_media import folder as folder
from test_signed_media import isolated_key as isolated_key
from test_signed_media import movie as movie
from test_signed_media import preview

from app import assets
from app.harness import media_proxy, track_a_mix
from app.integrations.media_prep import probe_video
from app.models import AssetVersion, AuditEvent
from app.workers import tasks


@pytest.fixture
def messages(workspace, folder, monkeypatch):
    *_, session = workspace
    queue = []
    monkeypatch.setattr(tasks, "engine", lambda: None)
    monkeypatch.setattr(tasks, "Session", lambda _: session())

    def send(*, args, retry):
        assert retry is False
        queue.append(args)

    monkeypatch.setattr(tasks.generate_proxy, "apply_async", send)
    return queue


def test_proxy_worker_route():
    app = tasks.celery_app
    name = "video_workbench.media_proxy.execute"
    assert name in app.tasks and tasks.generate_proxy.name == name
    queue = app.amqp.router.route({}, name)["queue"]
    assert queue.name == queue.routing_key == "track_a_mix"


def test_signed_proxy_keeps_edit_and_download_original(
    workspace, messages, folder, tmp_path, monkeypatch
):
    client, owner, guest, name, pid, session = workspace
    source = tmp_path / "vertical.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=green:s=1080x1920:r=24:d=1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(source),
        ],
        check=True,
    )
    original = source.read_bytes()
    upload = client.post(
        "uploads",
        headers=owner,
        json={
            "name": "vertical.mp4",
            "size_bytes": len(original),
            "project_id": pid,
            "scope": "internal_original",
        },
    ).json()["id"]
    assert (
        client.put(
            f"uploads/{upload}/content",
            headers={**owner, "Content-Type": "video/mp4"},
            content=original,
        ).status_code
        == 204
    )
    vid = client.post(f"uploads/{upload}/complete", headers=owner).json()["version_id"]
    base = f"asset-versions/{vid}"
    route = f"projects/{pid}/assets/{vid}/proxy"
    old = preview(client, base, owner)
    assert client.post(route).status_code == 401
    for role in ("member", "editor"):
        client.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": role})
        if role == "member":
            assert client.post(route, headers=guest).status_code == 403 and not messages
    other = client.post(
        "projects", headers=owner, json={"name": "Other", "product": "Test"}
    ).json()["id"]
    assert client.post(f"projects/{other}/assets/{vid}/proxy", headers=owner).status_code == 404
    assert client.post(route, headers=guest).status_code == 202
    assert client.post(route, headers=owner).json()["status"] == "queued"
    assert len(messages) == 1
    tasks.generate_proxy.run(*messages[0])
    tasks.generate_proxy.run(*messages[0])
    assert client.get(old).status_code == 404
    signed = preview(client, base, owner)
    data = client.get(signed).content
    assert data != original and client.get(base + "/content", headers=owner).content == original
    assert client.get(base + "/content?preview=true", headers=owner).content == data
    assert client.get(signed, headers={"Range": "bytes=0-7"}).content == data[:8]
    with session() as db:
        version = db.get_one(AssetVersion, UUID(vid))
        key = assets.proxy_key(version)
        assert version.proxy_720 == {
            "key": key,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        assert key.startswith(f"projects/{pid}/assets/{version.asset_id}/versions/{vid}/")
        meta = probe_video(folder / key)
        assert (meta.width, meta.height) == (720, 1280)
        assert (folder / version.storage_key).read_bytes() == original
        assert version.sha256 == hashlib.sha256(original).hexdigest()
        actions = db.scalars(
            select(AuditEvent.action)
            .where(AuditEvent.target_id == version.id, AuditEvent.action.like("asset.proxy%"))
            .order_by(AuditEvent.created_at)
        ).all()
        assert actions == [media_proxy.QUEUED, media_proxy.STARTED, media_proxy.READY]

        def render(cuts, output, audio):
            assert cuts[0].source.read_bytes() == original
            output.write_bytes(b"mix")
            return [12]

        monkeypatch.setattr(track_a_mix.mix, "render", render)
        track_a_mix._render(
            tmp_path,
            assets.storage(),
            {version.id: version},
            [{"asset_version_id": vid, "start_ms": 0, "frames": 12}],
            None,
        )
    ready = client.post(route, headers=owner)
    assert ready.status_code == 200 and ready.json()["status"] == "ready" and len(messages) == 1
    (folder / key).write_bytes(bytes(len(data)))
    assert client.get(signed).status_code == 404
    assert client.post(route, headers=owner).status_code == 202
    tasks.generate_proxy.run(*messages[1])
    assert client.get(preview(client, base, owner)).content == data


@pytest.mark.parametrize("failure", ["revoked", "tampered", "storage"])
def test_proxy_failure_is_audited_and_retryable(
    workspace, movie, messages, folder, monkeypatch, failure
):
    client, owner, guest, name, pid, session = workspace
    base, vid, original = movie
    path = f"projects/{pid}/assets/{vid}/proxy"
    client.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"})
    assert client.post(path, headers=guest).status_code == 202
    with session() as db:
        key = db.get_one(AssetVersion, UUID(vid)).storage_key
    if failure == "revoked":
        client.put(
            f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"}
        )
    elif failure == "tampered":
        (folder / key).write_bytes(bytes(len(original)))
    else:

        def corrupt(self, key, source):
            (folder / key).write_bytes(bytes(len(source.read())))

        monkeypatch.setattr(assets.LocalStorage, "put", corrupt)
    with pytest.raises(RuntimeError, match="proxy generation failed"):
        tasks.generate_proxy.run(*messages[0])
    with session() as db:
        assert db.get_one(AssetVersion, UUID(vid)).proxy_720 is None
        assert (
            db.scalar(
                select(AuditEvent.id).filter_by(target_id=UUID(vid), action=media_proxy.FAILED)
            )
            is not None
        )
    if failure != "tampered":
        assert client.get(base + "/content", headers=owner).content == original
    assert client.post(path, headers=owner).status_code == 202 and len(messages) == 2
    tasks.generate_proxy.run(*messages[0])
    tasks.generate_proxy.run(pid, vid, str(uuid4()))


def test_proxy_dispatch_failure_allows_immediate_retry(workspace, movie, messages, monkeypatch):
    client, owner, _, _, pid, _ = workspace
    path = f"projects/{pid}/assets/{movie[1]}/proxy"
    with monkeypatch.context() as patch:

        def offline(**kwargs):
            raise ConnectionError()

        patch.setattr(tasks.generate_proxy, "apply_async", offline)
        assert client.post(path, headers=owner).status_code == 503
    assert client.post(path, headers=owner).status_code == 202 and len(messages) == 1


def test_stale_proxy_ticket_cannot_replace_the_next_one(workspace, movie, messages):
    client, owner, _, _, pid, session = workspace
    _, vid, _ = movie
    route = f"projects/{pid}/assets/{vid}/proxy"
    assert client.post(route, headers=owner).status_code == 202
    with session() as db, db.begin():
        queued = db.scalars(
            select(AuditEvent).filter_by(target_id=UUID(vid), action=media_proxy.QUEUED)
        ).one()
        queued.created_at -= timedelta(hours=1)
    assert client.post(route, headers=owner).status_code == 202
    assert len(messages) == 2
    tasks.generate_proxy.run(*messages[0])
    with session() as db:
        assert db.get_one(AssetVersion, UUID(vid)).proxy_720 is None
    tasks.generate_proxy.run(*messages[1])
    assert client.post(route, headers=owner).status_code == 200
