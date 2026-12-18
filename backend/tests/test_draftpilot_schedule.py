"""No real devices, public providers or publishing credentials."""

import json
from datetime import datetime, timedelta
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr, ValidationError
from sqlalchemy import inspect, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_orchestrator_runtime import INI, POSTGRES
from test_orchestrator_runtime import isolated as isolated
from test_publishing import analysis as analysis
from test_publishing import approved, confirm, get, post, proposal, request
from test_publishing import draft as draft
from test_publishing import locked as locked
from test_publishing import selected_b as selected_b
from test_publishing import setup_story as setup_story
from test_publishing import story as story
from test_publishing import upload as upload

from app.core.config import get_settings
from app.harness import draftpilot as worker
from app.integrations.draftpilot import client as driver
from app.integrations.draftpilot.devices import Device
from app.integrations.storage import LocalStorage
from app.integrations.viral_pool import SHANGHAI
from app.models import DraftPilotJob as Job
from app.models import PublishAttempt, PublishPlan, PublishReceipt, now
from app.workers.tasks import celery_app, send_draft

PHONE = dict(key="slot1", label="测试槽位", base_url="http://127.0.0.1:1")
PNG = b"\x89PNG\r\n\x1a\n" + bytes(80)


@pytest.fixture
def slot(monkeypatch):
    monkeypatch.setattr(get_settings(), "draftpilot_devices_json", SecretStr(json.dumps([PHONE])))
    pending = []
    monkeypatch.setattr(worker, "enqueue", pending.append)
    return pending


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "http://8.8.8.8",
        "http://169.254.169.254",
        "https://127.0.0.1",
        "http://localhost:99999",
        "http://x@y:1",
        "http://user@127.0.0.1",
        "http://127.0.0.1/path",
        "http://172.32.0.1",
        "http://127.1",
        "http://0x7f000001",
        "http://localhost?target=x",
    ],
)
def test_invalid_device(url):
    with pytest.raises(ValidationError):
        Device(**dict(PHONE, base_url=url))


def test_stream_and_protocol(tmp_path, monkeypatch):
    slot = Device(**PHONE)
    client = driver.AScriptDraftPilotClient(slot, interval=0)
    blob = tmp_path / "sample.mp4"
    with blob.open("wb") as out:
        out.truncate(33 * 1024 * 1024)
    digest = sha256()
    for _ in range(528):
        digest.update(bytes(65536))
    sent = []
    headers = {}

    class Wire:
        def __init__(self, *args, **kwargs):
            self.status = 200

        def putrequest(self, method, url):
            assert method == "POST" and url.startswith("/api/file/upload?path=")

        def putheader(self, k, v):
            headers[k] = v

        def endheaders(self):
            pass

        def send(self, chunk):
            sent.append(len(chunk))

        def close(self):
            pass

        def getresponse(self):
            return self

        def read(self, n):
            return b'{"code":1}'

    monkeypatch.setattr(driver, "HTTPConnection", Wire)
    monkeypatch.setattr(Path, "read_bytes", Mock(side_effect=AssertionError("whole read")))
    monkeypatch.setattr(driver, "sleep", lambda s: None)
    calls = []

    def rpc(path, params=None, **kwargs):
        calls.append(path)
        if path == "/api/model/get":
            return {"code": 1, "data": {"path": "/project"}}
        if path == "/api/file/save":
            payload = json.loads(kwargs["form"]["content"])
            assert payload["job_id"] == "one"
            if "video_file" in payload:
                assert payload["caption_b64"] == "dGVzdA==" and payload["expected_duration"] == 2
        if path == "/api/file/get":
            if params["path"].endswith(".png"):
                return PNG
            return {"job_id": "one", "status": "failed", "screenshot": "/project/failure.png"}
        return {"code": 1}

    monkeypatch.setattr(client, "_call", rpc)
    job = driver.Transfer("one", blob, blob.stat().st_size, digest.hexdigest(), "test", 2)
    assert client.push(job).screenshot == PNG
    assert max(sent) <= 65536 and sum(sent) == int(headers["Content-Length"])
    assert calls.index("/api/model/stop") < calls.index("/api/model/run")
    assert not client._screenshot("/project", "../secret.png")
    assert not driver.image_type(PNG + bytes(driver.MAX_IMAGE))
    assert not driver.image_type(b"<html>")
    assert driver.image_type(b"\xff\xd8\xff") == "image/jpeg"
    monkeypatch.setattr(client, "_upload", lambda *a: None)
    monkeypatch.setattr(client, "_poll", Mock(side_effect=ConnectionResetError))
    assert client.push(job).status == "needs_review"
    assert calls.count("/api/model/run") == 2
    assert celery_app.amqp.router.route({}, send_draft.name)["queue"].name == "draftpilot_push"
    assert send_draft.max_retries == 0 and not send_draft.acks_late


@pytest.mark.parametrize(
    ("phase", "status", "starts"),
    [
        ("upload", "failed", 0),
        ("rejected", "failed", 1),
        ("gateway", "needs_review", 1),
        ("timeout", "needs_review", 1),
    ],
)
def test_device_failure_never_restarts(monkeypatch, phase, status, starts):
    client = driver.AScriptDraftPilotClient(Device(**PHONE), poll_timeout=0)
    wire = Mock()
    wire.getresponse.return_value.status = 504 if phase == "gateway" else 200
    wire.getresponse.return_value.read.return_value = (
        b'{"code":0}' if phase == "rejected" else b'{"code":1}'
    )
    stop_reply = Mock(status=200)
    stop_reply.read.return_value = b""
    wire.getresponse.side_effect = [stop_reply, wire.getresponse.return_value]
    monkeypatch.setattr(driver, "HTTPConnection", Mock(return_value=wire))
    monkeypatch.setattr(driver, "sleep", lambda seconds: None)
    monkeypatch.setattr(client, "_root", lambda: "/project")
    monkeypatch.setattr(client, "_save", Mock())
    upload = Mock(side_effect=ConnectionResetError if phase == "upload" else None)
    monkeypatch.setattr(client, "_upload", upload)
    job = driver.Transfer("example", Path("unused"), 10, "", "example", 1.5)
    assert client.push(job).status == status
    upload.assert_called_once()
    assert sum("/api/model/run?" in c.args[1] for c in wire.request.call_args_list) == starts


def test_probe_does_not_follow_redirect(monkeypatch):
    wire = Mock()
    wire.getresponse.return_value.status = 302
    connect = Mock(return_value=wire)
    monkeypatch.setattr(driver, "HTTPConnection", connect)
    assert not driver.AScriptDraftPilotClient(Device(**PHONE)).probe()
    connect.assert_called_once_with("127.0.0.1", 1, timeout=3)
    wire.request.assert_called_once()


def test_board_push_and_publish(workspace, selected_b, slot, tmp_path):
    c, owner, guest, name, pid, session = workspace
    path, cid, _ = selected_b
    c.put(
        f"projects/{pid}/members", json={"username": name, "role": "member"}, headers=owner
    ).raise_for_status()
    devices = get(c, guest, path + "/devices")
    assert devices == [dict(key="slot1", project="DraftPilotRunner", label="测试槽位", online=None)]
    assert get(c, guest, path + "/schedule")["unscheduled"][0]["candidate_id"] == cid
    assert c.get(path + "/schedule?days=15", headers=owner).status_code == 422
    row = post(c, owner, path + "/plans", proposal(cid), 201)
    push = path + "/draftpilot/push"
    data = request(device_key="slot1", plan_ids=[row["id"]])
    post(c, guest, push, data, 403)
    post(c, owner, push, data, 409)
    confirm(c, owner, path, row)
    post(c, owner, push, dict(data, base_url="http://127.0.0.1"), 422)
    post(c, owner, push, dict(data, device_key="unknown"), 422)
    batch = post(c, owner, push, data, 202)
    assert batch == post(c, owner, push, data, 202)
    if POSTGRES:
        with session() as db, db.begin():
            module = import_module("migrations.versions.0023_draftpilot_schedule")
            with (
                pytest.raises(DBAPIError, match="Downgrade refused"),
                db.begin_nested(),
                Operations.context(MigrationContext.configure(db.connection())),
            ):
                module.downgrade()
    assert slot == ["slot1"]
    assert batch["items"][0]["status"] == "push_queued"
    post(c, owner, push, request(device_key="slot1", plan_ids=data["plan_ids"]), 409)
    post(c, owner, path + "/exports", request(plan_ids=data["plan_ids"]), 409)
    assert c.get(path + "/exports/" + batch["id"] + "/download", headers=owner).status_code == 409
    mock = driver.MockDraftPilotClient()
    with session() as db:
        for _ in range(2):
            worker.execute(db, LocalStorage(tmp_path / "files"), "slot1", mock)
    assert len(mock.calls) == 1
    board = get(c, guest, path + "/schedule")
    assert not board["unscheduled"] and len(board["dates"]) == 7
    item = board["entries"][0]["attempt"]
    assert item["status"] == "draft_saved" and item["actual_duration"] == 1
    assert item["expected_duration"] == pytest.approx(1, abs=0.1)
    assert get(c, guest, f"projects/{pid}/overview")["publishing"]["attempts"]["draft_saved"] == 1
    link = path + "/attempts/" + item["attempt_id"] + "/confirm-published"
    for url in ("http://example.org/v", "https://user@host/v", "javascript:alert(1)"):
        post(c, owner, link, request(published_url=url), 422)
    proof = request(published_url="https://example.org/v/22", platform_video_id="22", note="已核对")
    post(c, guest, link, proof, 403)
    sent = post(c, owner, link, proof)
    assert post(c, owner, link, proof) == sent
    assert sent["published_at"] and sent["published_url"] == proof["published_url"]
    assert sent["status"] == "confirmed_sent" and len(sent["receipts"]) == 2
    post(c, owner, link, dict(proof, note="changed"), 409)
    assert (
        get(c, owner, f"projects/{pid}/overview")["publishing"]["attempts"]["confirmed_sent"] == 1
    )


def test_serial_failure_timeout_and_resolution(workspace, selected_b, slot, tmp_path):
    c, owner, guest, name, pid, session = workspace
    path, cid, _ = selected_b
    rows = [approved(c, owner, path, cid, account=f"@user{i}") for i in range(3)]
    push = path + "/draftpilot/push"
    batch = post(c, owner, push, request(device_key="slot1", plan_ids=[r["id"] for r in rows]), 202)
    one, two, three = [UUID(i["attempt_id"]) for i in batch["items"]]
    store = LocalStorage(tmp_path / "files")

    def process(result):
        client = driver.MockDraftPilotClient(result)
        with session() as db:
            worker.execute(db, store, "slot1", client)
        return client.calls

    assert process(driver.Result("failed", error="failed", screenshot=PNG)) == [
        batch["items"][0]["job_id"]
    ]
    shot = path + f"/attempts/{one}/screenshot"
    assert c.get(shot, headers=guest).status_code == 404
    c.put(
        f"projects/{pid}/members", json={"username": name, "role": "member"}, headers=owner
    ).raise_for_status()
    img = c.get(shot, headers=guest)
    assert (
        img.status_code == 200 and img.content == PNG and "private" in img.headers["cache-control"]
    )
    assert process(driver.Result("needs_review", error="timeout")) == [batch["items"][1]["job_id"]]
    assert slot == ["slot1", "slot1"]
    post(c, owner, push, request(device_key="slot1", plan_ids=[rows[0]["id"]]), 409)
    assert process(driver.Result("success")) == []
    with session() as db:
        assert db.get_one(PublishAttempt, one).status == "failed"
        assert db.get_one(PublishAttempt, two).status == "needs_review"
        assert db.get_one(PublishAttempt, three).status == "push_queued"
    post(
        c,
        owner,
        path + f"/attempts/{two}/resolve",
        request(outcome="retry_allowed", reason="核查未发"),
    )
    with session() as db, db.begin():
        jid = worker.claim(db, "slot1")
        assert jid and worker.claim(db, "slot1") is None
        job = db.get_one(Job, jid)
        assert job.attempt_id == three
        with pytest.raises(IntegrityError), db.begin_nested():
            db.scalar(select(Job).where(Job.attempt_id == one)).status = "running"
            db.flush()
        job.lease_expires_at = now() - timedelta(seconds=1)
    with session() as db, db.begin():
        worker.recover(db)
        assert db.get_one(PublishAttempt, three).status == "needs_review"
        assert len(list(db.scalars(select(PublishReceipt).filter_by(attempt_id=three)))) == 1
    assert not process(driver.Result("success"))


def test_tamper_does_not_reach_device_and_zip_receipt(workspace, selected_b, slot, tmp_path):
    c, user, _, _, _, session = workspace
    path, cid, _ = selected_b
    row = approved(c, user, path, cid)
    push = path + "/draftpilot/push"
    post(c, user, push, request(device_key="slot1", plan_ids=[row["id"]]), 202)
    with session() as db, db.begin():
        plan = db.get_one(PublishPlan, UUID(row["id"]))
        plan.snapshot = {**plan.snapshot, "caption_sha256": "0" * 64}
    client = driver.MockDraftPilotClient()
    with session() as db:
        worker.execute(db, LocalStorage(tmp_path / "files"), "slot1", client)
    assert not client.calls and get(c, user, path)["batches"][0]["items"][0]["status"] == "failed"
    another = approved(c, user, path, cid, account="another")
    item = post(c, user, path + "/exports", request(plan_ids=[another["id"]]), 201)["items"][0]
    assert (
        post(c, user, path + "/attempts/" + item["attempt_id"] + "/confirm-published", request())[
            "status"
        ]
        == "confirmed_sent"
    )


def test_conflict_across_midnight(workspace, selected_b):
    c, user, _, _, _, session = workspace
    path, cid, _ = selected_b
    day = (now().astimezone(SHANGHAI) + timedelta(days=2)).date()
    start = datetime.combine(day, datetime.min.time(), SHANGHAI)
    row = approved(c, user, path, cid, scheduled_at=(start + timedelta(minutes=10)).isoformat())
    prev = approved(
        c,
        user,
        path,
        cid,
        account="other",
        scheduled_at=(start - timedelta(minutes=10)).isoformat(),
    )
    with session() as db, db.begin():
        db.get_one(PublishPlan, UUID(prev["id"])).account_key = "demo1"
        db.get_one(PublishPlan, UUID(prev["id"])).output_version_id = uuid4()
    board = get(c, user, path + f"/schedule?start={day}&days=1")
    assert board["entries"][0]["plan"]["id"] == row["id"]
    assert board["entries"][0]["conflicts"] == [prev["id"]]
    assert board["days"][0]["gap"] == 0


@pytest.mark.skipif(not POSTGRES, reason="PostgreSQL migration")
def test_schedule_migration(isolated):
    cfg = Config(INI)
    base, head = "0022_daily_automation", "0023_draftpilot_schedule"
    command.upgrade(cfg, base)
    command.upgrade(cfg, head)
    command.downgrade(cfg, base)
    assert "draftpilot_jobs" not in inspect(isolated).get_table_names()
    command.upgrade(cfg, head)
    assert "draftpilot_jobs" in inspect(isolated).get_table_names()


def test_two_workers_one_slot(isolated):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy.orm import Session

    from app.models import AuditEvent, PublishBatch

    actor, pid, first, second = uuid4(), uuid4(), uuid4(), uuid4()
    if POSTGRES:
        # Minimal parent keys in an isolated schema. Use the real queue tables and indexes.
        with isolated.begin() as conn:
            for table, value in (("users", actor), ("projects", pid), ("publish_plans", first)):
                conn.exec_driver_sql(f"CREATE TABLE {table} (id UUID PRIMARY KEY)")
                conn.exec_driver_sql(f"INSERT INTO {table} VALUES (%s)", (value,))
            conn.exec_driver_sql("INSERT INTO publish_plans VALUES (%s)", (second,))
            for model in (PublishBatch, PublishAttempt, Job, AuditEvent):
                model.__table__.create(conn)
    with Session(isolated) as db, db.begin():
        batch = PublishBatch(project_id=pid, actor_id=actor)
        db.add(batch)
        db.flush()
        for n, plan in enumerate((first, second), 1):
            attempt = PublishAttempt(
                batch_id=batch.id,
                plan_id=plan,
                row=n,
                delivery_channel="draftpilot",
                device_key="slot",
                status="push_queued",
            )
            db.add(attempt)
            db.flush()
            db.add(Job(attempt_id=attempt.id, job_id=str(n), device_key="slot", project_id=pid))

    start = Barrier(2)

    def run(_):
        with Session(isolated) as db, db.begin():
            start.wait(timeout=8)
            return worker.claim(db, "slot")

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(i is not None for i in pool.map(run, range(2))) == 1
    with Session(isolated) as db:
        assert db.scalar(select(Job).filter_by(status="running")).job_id == "1"
        assert db.scalar(select(Job).filter_by(status="queued")).job_id == "2"


def test_sqlite_batch_migration():
    from sqlalchemy import create_engine, text

    engine = create_engine("sqlite://")
    module = import_module("migrations.versions.0023_draftpilot_schedule")
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql(
            "CREATE TABLE publish_attempts (id CHAR(32) PRIMARY KEY, "
            "status TEXT CONSTRAINT ck_publish_attempt CHECK(status IN ('exported','failed')))"
        )
        conn.exec_driver_sql("INSERT INTO publish_attempts VALUES ('a','exported')")
        module.upgrade()
        assert conn.scalar(text("SELECT delivery_channel FROM publish_attempts")) == "offline_zip"
        conn.exec_driver_sql("UPDATE publish_attempts SET status='draft_saved'")
        with pytest.raises(RuntimeError, match="refused"):
            module.downgrade()
        conn.exec_driver_sql("UPDATE publish_attempts SET status='exported'")
        module.downgrade()
        assert conn.scalar(text("SELECT status FROM publish_attempts")) == "exported"
