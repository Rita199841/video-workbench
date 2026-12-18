"""Project permissions, immutable timeline drafts and true offline picture samples."""

import hashlib
import os
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from test_orchestrator_runtime import INI
from test_orchestrator_runtime import isolated as isolated
from test_render_reviews import (
    analysis as analysis,
)
from test_render_reviews import (
    draft as draft,
)
from test_render_reviews import (
    first as first,
)
from test_render_reviews import (
    locked as locked,
)
from test_render_reviews import (
    post,
)
from test_render_reviews import (
    returned as returned,
)
from test_render_reviews import (
    setup_story as setup_story,
)
from test_render_reviews import (
    story as story,
)
from test_render_reviews import (
    upload as upload,
)

from app.harness import render_edits
from app.harness.edit_plan import sample_key
from app.integrations.storage import LocalStorage
from app.models import RenderEdit, RenderRun, now
from app.workers.celery_app import celery_app


@pytest.fixture
def edit(workspace, first, returned, monkeypatch):
    c, owner, *_ = workspace
    path = f"renders/{first['id']}"
    sheet = c.get(path + "/review", headers=owner).json()
    rows = [dict(duration_ms=s["duration_ms"], subtitle=s["subtitle"]) for s in sheet["shots"]]
    rows[-1]["caption_style"] = dict(x=360, y=860, font_size=60)
    data = {
        k: returned[1][k]
        for k in ("request_key", "output_version_id", "comment_id", "asset_version_id")
    }
    data["shots"] = rows
    queue = []
    monkeypatch.setattr(render_edits, "enqueue", queue.append)
    return path + "/edits", data, queue


def approval(data, **kw):
    return dict(
        output_version_id=data["output_version_id"], request_key=str(uuid4()), confirmed=True, **kw
    )


def test_draft_guard_and_lock(workspace, edit, locked, analysis):
    c, owner, guest, name, pid, session = workspace
    path, data, queue = edit
    post(c, guest, path, data, 404)
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.get(path, headers=guest).status_code == 403
    post(c, guest, path, data, 403)
    for changes, status in [
        ({"output_version_id": str(uuid4())}, 409),
        ({"comment_id": str(uuid4())}, 422),
        ({"shots": data["shots"][:-1]}, 422),
        ({"asset_version_id": analysis[1]["asset_version_id"]}, 422),
        ({"picture": "推近或更换人物"}, 422),
        ({"picture": "暖色 冷色"}, 422),
        ({"storage_key": "foreign"}, 422),
        ({"shots": [*data["shots"][:-1], dict(subtitle="治近视", duration_ms=1000)]}, 422),
        ({"shots": [*data["shots"][:-1], dict(subtitle="新文字", duration_ms=900)]}, 422),
    ]:
        post(c, owner, path, data | changes, status)
    result = post(c, owner, path, data, 201)
    assert result == post(c, owner, path, data, 201)
    post(c, owner, path, data | {"picture": "调亮"}, 409)
    assert not queue and len(locked[2]) == 1
    url = path + "/" + result["id"] + "/confirm"
    body = approval(data)
    post(c, guest, url, body, 403)
    post(c, owner, url, body | {"confirmed": False}, 422)
    job = post(c, owner, url, body, 202)
    assert post(c, owner, url, body, 202) == job
    post(c, owner, url, approval(data), 409)
    post(c, owner, path, data | {"request_key": str(uuid4())}, 409)
    child = locked[-1](job["id"])
    assert child["review_status"] == "waiting_review"
    sheet = c.get("renders/" + job["id"] + "/review", headers=owner).json()
    assert sheet["shots"][-1]["caption_style"] == data["shots"][-1]["caption_style"]
    assert locked[-2].call_args.args[1][-1]["caption_style"]["font_size"] == 60
    with session() as db:
        base = db.get_one(RenderRun, UUID(result["render_id"]))
        assert not base.selected_output_version_id and "styles" not in base.inputs


def test_local_picture_checks_exact_bytes_and_repaired_shot(workspace, edit, locked, tmp_path):
    c, owner, _, _, pid, session = workspace
    path, data, queue = edit
    data["picture"] = "调暖、提亮"
    result = post(c, owner, path, data, 201)
    assert result["status"] == "queued" and queue == [UUID(result["id"])]
    url = path + "/" + result["id"]
    post(c, owner, url + "/confirm", approval(data), 409)
    assert c.get(url + "/video", headers=owner).status_code == 409
    store = LocalStorage(tmp_path / "files")
    with session() as db:
        render_edits.execute(db, store, queue[0])
        render_edits.execute(db, store, queue[0])
    result = c.get(path, headers=owner).json()[0]
    assert result["status"] == "ready"
    sample = result["sample"]
    assert sample["engine"] == "local"
    video = c.get(url + "/video", headers=owner)
    assert hashlib.sha256(video.content).hexdigest() == sample["sha256"]
    assert (
        c.get(url + "/video", headers={**owner, "Range": "bytes=0-3"}).content == video.content[:4]
    )
    post(c, owner, url + "/confirm", approval(data, sample_sha256="0" * 64), 409)
    body = approval(data, sample_sha256=sample["sha256"])
    file = tmp_path / "files" / sample_key(UUID(pid), queue[0])
    file.write_bytes(b"x" * len(video.content))
    assert c.get(url + "/video", headers=owner).status_code == 409
    post(c, owner, url + "/confirm", body, 409)
    file.write_bytes(video.content)
    job = post(c, owner, url + "/confirm", body, 202)
    renderer = locked[-2]
    original = renderer.side_effect

    def render(directory, shots, clips):
        assert shots[-1]["picture_id"] == result["id"]
        assert all("picture_id" not in s for s in shots[:-1])
        assert clips.pop(result["id"]).read_bytes() == video.content
        return original(directory, shots, clips)

    renderer.side_effect = render
    assert locked[-1](job["id"])["review_status"] == "waiting_review"
    assert (
        celery_app.amqp.router.route({}, "video_workbench.picture.execute")["queue"].name
        == "track_a_mix"
    )


def test_expired_and_revoked_samples_cannot_run(workspace, edit, tmp_path):
    c, owner, guest, name, pid, session = workspace
    path, data, queue = edit

    def role(value):
        c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": value})

    role("editor")
    post(c, guest, path, dict(data, picture="特写"), 201)
    role("member")
    with session() as db:
        render_edits.execute(db, LocalStorage(tmp_path / "files"), queue[0])
        assert db.get_one(RenderEdit, queue[0]).status == "failed"
    post(c, owner, path, dict(data, picture="特写", request_key=str(uuid4())), 201)
    with session() as db:
        item = db.get_one(RenderEdit, queue[1])
        item.created_at = now() - timedelta(minutes=2)
        assert render_edits.recover(db) == [queue[1]]
        item.status = "running"
        item.started_at = now() - timedelta(minutes=15)
        assert not render_edits.recover(db)
        assert item.status == "failed"


@pytest.mark.skipif(os.getenv("M1_TEST_POSTGRES") != "1", reason="PostgreSQL-only migration")
def test_edits_migration_guard(isolated):
    cfg = Config(INI)
    command.upgrade(cfg, "0021_render_edits")
    command.downgrade(cfg, "0020_orchestrator_runtime")
    assert "render_edits" not in inspect(isolated).get_table_names()
    command.upgrade(cfg, "0021_render_edits")
    # Exercise the safety guard without generating synthetic account and review history.
    with isolated.begin() as db:
        db.execute(text("ALTER TABLE render_edits RENAME TO real_edits"))
        db.execute(text("CREATE TABLE render_edits AS SELECT 1 AS id"))
    with pytest.raises(DBAPIError, match="Downgrade refused"):
        command.downgrade(cfg, "0020_orchestrator_runtime")
