"""Keep the CI media checks synthetic and cheap. No real 4K transcode here."""

import asyncio
from hashlib import file_digest, sha256
from tempfile import TemporaryFile
from uuid import uuid4
from zipfile import ZipFile

from app import publish_media
from app.core.config import Settings, get_settings
from app.integrations import hypit, publish_pack
from app.integrations.track_a import mix
from app.media_response import CHUNK, media_response
from app.models import PublishPlan
from app.workers import tasks


def test_media_configuration(workspace, monkeypatch):
    client, owner, _, _, pid, _ = workspace
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    monkeypatch.setenv("MAX_MIX_OUTPUT_MB", "2")
    settings = Settings(_env_file=None)
    assert (settings.upload_bytes, settings.output_bytes) == (2**20, 2**21)
    current = get_settings()
    monkeypatch.setattr(current, "max_upload_mb", settings.max_upload_mb)
    monkeypatch.setattr(current, "mix_output_width", "2160")
    monkeypatch.setattr(current, "hypit_output_width", "2160")
    assert mix.dimensions() == hypit.dimensions() == (2160, 3840)
    data = dict(project_id=pid, name="test.mp4", reference_url="https://example.org/video")
    result = client.post("uploads", headers=owner, json={**data, "size_bytes": 2**20 + 1})
    assert result.status_code == 413
    result = client.post("uploads", headers=owner, json={**data, "size_bytes": 2**20})
    assert result.status_code == 201
    url = f"uploads/{result.json()['id']}/content"
    assert (
        client.put(
            url, headers={**owner, "Content-Type": "video/mp4"}, content=bytes(2**20 + 1)
        ).status_code
        == 413
    )


def test_large_snapshot_and_archive_use_only_bounded_reads(tmp_path):
    size = 33 * 1024**2
    path = tmp_path / "synthetic.mp4"
    with path.open("w+b") as stream:
        stream.truncate(size)
        digest = file_digest(stream, "sha256").hexdigest()
    pid, oid = uuid4(), uuid4()
    key = publish_media.storage_key(pid, oid, "B")
    plan = PublishPlan(
        project_id=pid,
        output_version_id=oid,
        video_storage_key=key,
        snapshot={"line": "B", "video_size": size, "video_sha256": digest},
    )

    class Guard:
        def open(self, requested):
            assert requested == key
            return self

        def __enter__(self):
            self.stream = path.open("rb")
            return self

        def read(self, count):
            assert 0 < count <= CHUNK
            return self.stream.read(count)

        def __exit__(self, *args):
            self.stream.close()

    store = Guard()
    tags = ["#demo", "#test", "#sample"]
    caption = publish_pack.caption("Sample", tags)
    row = dict(
        attempt_id=str(uuid4()),
        plan_id=str(uuid4()),
        candidate_id=str(uuid4()),
        output_version_id=str(oid),
        version=1,
        title="Sample",
        hashtags=tags,
        video_size=size,
        video_sha256=digest,
        storage_key=key,
        caption_sha256=sha256(caption.encode()).hexdigest(),
    )
    with TemporaryFile() as out:
        publish_pack.pack(uuid4(), [row], store, out)
        with ZipFile(out) as archive, archive.open(archive.namelist()[-1]) as video:
            assert file_digest(video, "sha256").hexdigest() == digest

    response = media_response(None, lambda out: publish_media.read_video(store, plan, out))
    assert response.headers["content-length"] == str(size)
    received = sha256()

    async def send(event):
        body = event.get("body", b"")
        assert len(body) <= CHUNK
        received.update(body)

    asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, send))
    assert received.hexdigest() == digest
    assert response.stream.closed


def test_celery_routes_every_execute_and_recovery_to_a_consumer():
    app = tasks.celery_app
    assert set(app.amqp.queues) == {
        "video-workbench",
        "track_a_mix",
        "hypit_render",
        "draftpilot_push",
    }
    assert not app.conf.task_create_missing_queues
    jobs = {
        "track_a_mix": "track_a_mix",
        "render": "hypit_render",
        "video_analysis": "video-workbench",
        "storyboard": "video-workbench",
        "title_rewrite": "video-workbench",
    }
    schedule = app.conf.beat_schedule
    assert len(schedule) == 6
    assert {entry["task"] for entry in schedule.values()} == {
        f"video_workbench.{job}.recover" for job in jobs
    } | {"video_workbench.daily.scan"}
    for job, queue in jobs.items():
        for suffix, target in (("execute", queue), ("recover", "video-workbench")):
            name = f"video_workbench.{job}.{suffix}"
            assert name in app.tasks
            route = app.amqp.router.route({}, name)["queue"]
            assert route.name == route.routing_key == target
