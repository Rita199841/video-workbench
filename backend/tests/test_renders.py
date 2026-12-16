"""Exercise the locked script, render queue and private delivery with a fake local renderer."""

import hashlib
import json
from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from test_storyboard import analysis as analysis
from test_storyboard import reconcile
from test_storyboard import setup_story as setup_story
from test_storyboard import story as story
from test_storyboard import upload as upload

from app.harness import renders as service
from app.integrations.storage import LocalStorage
from app.models import Asset, AssetVersion, RenderRun, now

ARTIFACTS = {"video": b"rendered MP4", "svml": b"<svml/>", "project": b"project ZIP"}


@pytest.fixture
def draft(workspace, story, tmp_path, monkeypatch):
    c, owner, _, _, _, session = workspace
    path, data, _, _, generate = story
    run = generate(c.post(path, headers=owner, json=data).json()["id"])
    reconcile(c, owner, run["charge_id"], 4)
    url = f"storyboards/{run['id']}"
    queue = []
    monkeypatch.setenv("HYPIT_RENDER_ENABLED", "1")
    monkeypatch.setattr(service, "enqueue", queue.append)
    monkeypatch.setitem(service.RenderSettings.model_config, "env_file", None)

    def fake_render(directory, shots, clips):
        assert not any(directory.iterdir())
        assert list(clips) == data["asset_version_ids"]
        source = clips[shots[0]["asset_version_id"]]
        assert source.read_bytes() == (tmp_path / "blue.mp4").read_bytes()
        video, svml = directory / "final.mp4", directory / "main.svml"
        video.write_bytes(ARTIFACTS["video"])
        svml.write_bytes(ARTIFACTS["svml"])
        (directory / "project.zip").write_bytes(ARTIFACTS["project"])
        receipt = {"local_requests": 5, "provider_requests": 0, "frame_count": 30}
        (directory / "delivery.json").write_text(json.dumps(receipt))
        return video, svml

    render = Mock(side_effect=fake_render)
    monkeypatch.setattr(service.hypit, "render", render)

    def execute(run_id):
        with session() as db:
            service.execute(db, LocalStorage(tmp_path / "files"), UUID(run_id))
        rows = c.get(f"{url}/renders", headers=owner).json()["runs"]
        return next(row for row in rows if row["id"] == run_id)

    return url, run["latest"], queue, render, execute


def request_for(version):
    return {"request_key": str(uuid4()), "script_version_id": version["id"], "confirmed": True}


def confirm(client, owner, url, version):
    body = {"version_id": version["id"], "confirmed": True}
    locked = client.post(f"{url}/confirm", headers=owner, json=body)
    assert locked.json()["status"] == "confirmed"


@pytest.fixture
def locked(workspace, draft):
    c, owner, *_ = workspace
    url, version, queue, render, execute = draft
    confirm(c, owner, url, version)
    return f"{url}/renders", request_for(version), queue, render, execute


def test_render_requires_latest_locked_version(workspace, draft):
    c, owner, *_ = workspace
    url, first, queue, render, _ = draft
    path = f"{url}/renders"
    stale = request_for(first)
    assert c.post(path, headers=owner, json=stale).status_code == 409
    revision = {
        "request_key": str(uuid4()),
        "previous_version": 1,
        "shots": [{**first["shots"][0], "subtitle": "带上便携灯出发"}],
    }
    latest = c.post(f"{url}/versions", headers=owner, json=revision).json()
    confirm(c, owner, url, latest)
    assert c.post(path, headers=owner, json=stale).status_code == 409
    assert not queue
    submitted = c.post(path, headers=owner, json=request_for(latest))
    assert submitted.status_code == 202 and submitted.json()["script_version_id"] == latest["id"]
    assert queue == [UUID(submitted.json()["id"])]
    render.assert_not_called()


def test_render_permissions_opt_in_and_confirmation(workspace, locked, monkeypatch):
    c, owner, guest, name, pid, _ = workspace
    url, data, queue, render, _ = locked
    assert c.get(url).status_code == 401
    assert c.get(url, headers=guest).status_code == 404
    assert c.post(url, headers=guest, json=data).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.get(url, headers=guest).json()["enabled"] is True
    assert c.post(url, headers=guest, json=data).status_code == 403
    for bad in [False, 1, None]:
        assert c.post(url, headers=owner, json={**data, "confirmed": bad}).status_code == 422
    monkeypatch.setenv("HYPIT_RENDER_ENABLED", "0")
    assert c.get(url, headers=owner).json()["enabled"] is False
    assert c.post(url, headers=owner, json=data).status_code == 503
    assert c.get(url, headers=owner).json()["runs"] == queue == []
    render.assert_not_called()


def test_delivery_idempotency_and_private_downloads_without_model_fees(workspace, locked):
    c, owner, guest, name, pid, _ = workspace
    url, data, queue, render, execute = locked
    ledger, budget = (f"projects/{pid}/cost-{suffix}" for suffix in ("entries", "budget"))
    charges = c.get(ledger, headers=owner).json()
    balance = c.get(budget, headers=owner).json()
    accepted = c.post(url, headers=owner, json=data)
    assert accepted.status_code == 202
    run = accepted.json()
    assert run["status"] == "queued" and run["project_id"] == pid
    assert run["request_key"] == data["request_key"]
    assert c.post(url, headers=owner, json=data).json()["id"] == run["id"]
    other = {**data, "request_key": str(uuid4())}
    assert c.post(url, headers=owner, json=other).status_code == 409
    assert queue == [UUID(run["id"])]
    base = f"renders/{run['id']}"
    assert c.get(f"{base}/video", headers=owner).status_code == 409
    result = execute(run["id"])
    assert result["status"] == "waiting_review" and result["output_version_id"]
    assert result["frame_count"] == 30 and result["duration_ms"] == 1000
    assert result["mp4_sha256"] == hashlib.sha256(ARTIFACTS["video"]).hexdigest()
    assert result["mp4_size"] == len(ARTIFACTS["video"]) and result["elapsed_ms"] >= 0
    assert execute(run["id"]) == result
    assert c.post(url, headers=owner, json=data).json() == result
    assert c.get(url, headers=owner).json()["runs"] == [result]
    assert queue == [UUID(run["id"])]
    render.assert_called_once()
    assert c.get(ledger, headers=owner).json() == charges
    assert c.get(budget, headers=owner).json() == balance

    for kind, content in ARTIFACTS.items():
        endpoint = f"{base}/{kind}"
        assert c.get(endpoint, headers=guest).status_code == 404
        response = c.get(endpoint, headers=owner)
        assert response.status_code == 200 and response.content == content
        assert "no-store" in response.headers["cache-control"]
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "member"})
    assert c.get(f"{base}/video", headers=guest).content == ARTIFACTS["video"]
    part = c.get(f"{base}/video", headers={**guest, "Range": "bytes=1-3"})
    assert part.status_code == 206 and part.content == ARTIFACTS["video"][1:4]
    for kind in ("project", "svml"):
        assert c.get(f"{base}/{kind}", headers=guest).status_code == 403
    c.put(members, headers=owner, json={"username": name, "role": "editor"})
    assert c.get(f"{base}/project", headers=guest).content == ARTIFACTS["project"]
    c.delete(f"{members}/{name}", headers=owner)
    assert c.get(f"{base}/video", headers=guest).status_code == 404


@pytest.mark.parametrize("change", ["editor_removed", "reference_only", "tampered"])
def test_worker_rechecks_access_and_input_integrity(workspace, locked, draft, tmp_path, change):
    c, owner, guest, name, pid, session = workspace
    url, data, _, render, execute = locked
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "editor"})
    run_id = c.post(url, headers=guest, json=data).json()["id"]
    if change == "editor_removed":
        assert c.delete(f"{members}/{name}", headers=owner).status_code == 204
    else:
        version_id = UUID(draft[1]["shots"][0]["asset_version_id"])
        with session() as db:
            version = db.get_one(AssetVersion, version_id)
            if change == "reference_only":
                db.get_one(Asset, version.asset_id).scope = "reference_only"
                db.commit()
            else:
                path = tmp_path / "files" / version.storage_key
                path.write_bytes(b"x" * version.size_bytes)
    failed = execute(run_id)
    assert failed["status"] == "failed" and failed["output_version_id"] is None
    render.assert_not_called()


def test_render_failure_does_not_publish_or_retry(workspace, locked):
    c, owner, *_ = workspace
    url, data, queue, render, execute = locked
    render.side_effect = RuntimeError("private diagnostic detail")
    run_id = c.post(url, headers=owner, json=data).json()["id"]
    failed = execute(run_id)
    assert failed["status"] == "failed" and failed["error"]
    assert "private diagnostic detail" not in failed["error"]
    assert failed["output_version_id"] is None
    for kind in ARTIFACTS:
        assert c.get(f"renders/{run_id}/{kind}", headers=owner).status_code == 409
    assert execute(run_id) == failed
    assert c.post(url, headers=owner, json=data).json() == failed
    assert queue == [UUID(run_id)]
    render.assert_called_once()


def test_recovery_only_requeues_unclaimed_unexpired_jobs(workspace, locked):
    c, owner, _, _, _, session = workspace
    url, data, _, render, execute = locked
    run_id = c.post(url, headers=owner, json=data).json()["id"]
    rid = UUID(run_id)
    with session() as db:
        row = db.get_one(RenderRun, rid)
        row.created_at = now() - timedelta(minutes=2)
        db.commit()
        assert rid in service.recover(db)
        row.status = "running"
        row.started_at = now() - service.RUN_TTL - timedelta(seconds=1)
        db.commit()
        assert rid not in service.recover(db)
    assert execute(run_id)["status"] == "failed"
    render.assert_not_called()


def test_private_download_rejects_same_size_corruption(workspace, locked, tmp_path):
    c, owner, _, _, pid, _ = workspace
    url, data, _, _, execute = locked
    run_id = c.post(url, headers=owner, json=data).json()["id"]
    result = execute(run_id)
    folder = tmp_path / "files" / "projects" / pid / "deliveries" / result["output_version_id"]
    for kind, (name, _) in service.FILES.items():
        path = folder / name
        path.write_bytes(b"x" * path.stat().st_size)
        assert c.get(f"renders/{run_id}/{kind}", headers=owner).status_code == 409


def test_revoked_during_render_never_releases_private_files(workspace, locked, tmp_path):
    c, owner, guest, name, pid, _ = workspace
    url, data, _, renderer, execute = locked
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "editor"})
    run_id = c.post(url, headers=guest, json=data).json()["id"]
    render = renderer.side_effect

    def revoke(*args):
        files = render(*args)
        assert c.delete(f"{members}/{name}", headers=owner).status_code == 204
        return files

    renderer.side_effect = revoke
    result = execute(run_id)
    assert result["status"] == "failed" and result["output_version_id"] is None
    assert c.get(f"renders/{run_id}/video", headers=owner).status_code == 409
    assert c.get(f"renders/{run_id}/video", headers=guest).status_code == 404
    exports = tmp_path / "files" / "projects" / pid / "deliveries"
    assert not any(p.is_file() for p in exports.rglob("*"))
