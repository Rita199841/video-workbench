import os
import secrets
import shutil
import subprocess
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.assets import storage
from app.auth import make_user, transaction
from app.core.config import get_settings
from app.core.database import Base, make_engine
from app.integrations.storage import LocalStorage
from app.main import app
from app.models import AuditEvent, Member, Project
from app.projects import reserve


@pytest.fixture
def workspace(tmp_path):
    if os.getenv("M1_TEST_POSTGRES") == "1":
        assert get_settings().postgres_db.endswith("_test")
        engine = make_engine()
    else:
        engine = create_engine(f"sqlite:///{tmp_path / 'test.sqlite'}")
        Base.metadata.create_all(engine)

    # One outer transaction per test. Exercise the migrated schema without keeping fixtures.
    with engine.connect() as connection:
        outer = connection.begin()

        def session():
            return Session(bind=connection, join_transaction_mode="create_savepoint")

        def override():
            with session() as db:
                yield db
                db.commit()

        app.dependency_overrides[transaction] = override
        app.dependency_overrides[storage] = lambda: LocalStorage(tmp_path / "files")
        try:
            with TestClient(app, base_url="http://testserver/api/v1/") as client:
                accounts = []
                for prefix in ("owner", "guest"):
                    username = prefix + secrets.token_hex(5)
                    password = secrets.token_urlsafe(24)
                    with session() as db, db.begin():
                        db.add(make_user(username, password))
                    r = client.post("auth/login", json={"username": username, "password": password})
                    assert r.status_code == 200
                    auth = {"Authorization": "Bearer " + r.json()["access_token"]}
                    assert client.get("auth/me", headers=auth).json()["username"] == username
                    accounts.append((username, auth))
                (_, owner), (guest_name, guest) = accounts
                r = client.post(
                    "projects",
                    headers=owner,
                    json={
                        "name": "示例",
                        "product": "lamp",
                        "claims": ["便携"],
                        "forbidden": ["治近视"],
                    },
                )
                assert r.status_code == 201, r.text
                pid = r.json()["id"]
                yield client, owner, guest, guest_name, pid, session
        finally:
            app.dependency_overrides.clear()
            outer.rollback()
    engine.dispose()


def test_membership_and_logout(workspace):
    c, owner, guest, name, pid, _ = workspace
    assert c.get("projects").status_code == 401
    assert c.get("projects", headers=guest).json() == []
    base = f"projects/{pid}"
    assert c.get(base, headers=guest).status_code == 404
    assert c.get(base + "/cost-summary", headers=guest).status_code == 404
    assert c.get("assets", params={"project_id": pid}, headers=guest).status_code == 404
    grant = {"username": name, "role": "member"}
    assert c.put(base + "/members", headers=owner, json=grant).status_code == 204
    assert c.get(base, headers=guest).json()["role"] == "member"
    assert c.put(base + "/members", headers=guest, json=grant).status_code == 403
    budget = base + "/cost-budget"
    assert c.put(budget, headers=guest, json={"limit_cents": 500}).status_code == 403
    assert (
        c.put(base + "/members", headers=owner, json={**grant, "role": "editor"}).status_code == 204
    )
    assert c.put(budget, headers=guest, json={"limit_cents": 500}).status_code == 200
    remove = f"{base}/members/{name}"
    assert c.delete(remove, headers=guest).status_code == 403
    assert c.delete(remove, headers=owner).status_code == 204
    assert c.get(base, headers=guest).status_code == 404
    assert c.get(budget, headers=guest).status_code == 404
    assert c.post("auth/logout", headers=guest).status_code == 204
    assert c.get(base, headers=guest).status_code == 401


def test_reservations_charges_and_audit(workspace):
    c, owner, _, _, pid, session = workspace
    path = f"projects/{pid}/cost-budget"
    assert c.put(path, headers=owner, json={"limit_cents": -1}).status_code == 422
    assert c.put(path, headers=owner, json={"limit_cents": 1600}).status_code == 200
    with session() as db, db.begin():
        project = db.scalars(select(Project).where(Project.id == UUID(pid))).one()
        project_id = project.id
        member = db.get(Member, (project.id, project.owner_id))
        first = reserve(db, member, "pilot", 500)
        assert reserve(db, member, "pilot", 500).id == first.id
        with pytest.raises(HTTPException) as err:
            reserve(db, member, "other", 1101)
        assert err.value.status_code == 409
        with pytest.raises(HTTPException):
            reserve(db, member, "pilot", 501)

    assert c.put(path, headers=owner, json={"limit_cents": 499}).status_code == 409
    entries = f"projects/{pid}/cost-entries"
    data = {"event_key": "demo-1", "tool": "GPU", "evidence": "test receipt"}
    row = c.post(entries, headers=owner, json=data).json()
    assert row["amount_cents"] is None and row["billing_status"] == "pending"
    assert c.post(entries, headers=owner, json=data).json()["id"] == row["id"]
    assert c.post(entries, headers=owner, json={**data, "amount_cents": 200}).status_code == 409
    confirmed = {**data, "event_key": "demo-2", "amount_cents": 200}
    assert c.post(entries, headers=owner, json=confirmed).status_code == 200
    assert len(c.get(entries, headers=owner).json()) == 2
    summary = c.get(f"projects/{pid}/cost-summary", headers=owner).json()
    assert summary == {
        "project_id": pid,
        "limit_cents": 1600,
        "currency": "CNY",
        "reserved_cents": 500,
        "available_cents": 900,
        "confirmed_cents": 200,
        "pending_count": 1,
    }
    with session() as db:
        actions = list(
            db.scalars(select(AuditEvent.action).where(AuditEvent.project_id == project_id))
        )
        assert actions.count("charge.recorded") == 2 and actions.count("budget.reserved") == 1


def test_ticket_permissions_rechecked(workspace):
    c, owner, guest, name, pid, _ = workspace
    members = f"projects/{pid}/members"
    c.put(members, json={"username": name, "role": "editor"}, headers=owner)
    data = {"name": "sample.mp4", "project_id": pid, "scope": "internal_original", "size_bytes": 4}
    ticket = c.post("uploads", headers=guest, json=data).json()["id"]
    url = f"uploads/{ticket}/content"
    headers = {**guest, "Content-Type": "video/mp4"}
    c.put(members, json={"username": name, "role": "member"}, headers=owner)
    assert c.put(url, headers=headers, content=b"abcd").status_code == 403
    assert c.post(f"uploads/{ticket}/complete", headers=guest).status_code == 403
    c.delete(f"{members}/{name}", headers=owner)
    assert c.put(url, headers=headers, content=b"abcd").status_code == 404


def test_upload_scope_and_bad_content(workspace):
    c, owner, guest, name, pid, _ = workspace
    data = {"project_id": pid, "name": "sample.mp4", "scope": "internal_original", "size_bytes": 12}
    assert c.post("uploads", headers=guest, json=data).status_code == 404
    c.put(f"projects/{pid}/members", json={"username": name, "role": "member"}, headers=owner)
    assert c.post("uploads", headers=guest, json=data).status_code == 403
    data["scope"] = "reference_only"
    assert c.post("uploads", headers=guest, json=data).status_code == 422
    data["reference_url"] = "https://example.org/source"
    ticket = c.post("uploads", headers=guest, json=data).json()["id"]
    finish = f"uploads/{ticket}/complete"
    assert c.post(finish, headers=guest).status_code == 409
    assert c.post(finish, headers=owner).status_code == 404
    upload = f"uploads/{ticket}/content"
    headers = {**guest, "Content-Type": "video/mp4"}
    assert c.put(upload, content=b"tiny", headers=headers).status_code == 422
    assert c.put(upload, content=b"too many bytes", headers=headers).status_code == 413
    assert c.put(upload, content=b"fakeftypfile", headers=headers).status_code == 204
    assert c.post(finish, headers=guest).status_code == 422
    assert c.get("assets", params={"project_id": pid}, headers=owner).json() == []


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="Install FFmpeg and FFprobe for MP4 acceptance",
)
def test_mp4_ingest_and_download(workspace, tmp_path: Path):
    c, owner, guest, _, pid, _ = workspace
    path = tmp_path / "demo.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=blue:size=64x64:duration=1",
            "-c:v",
            "mpeg4",
            str(path),
        ],
        check=True,
    )
    content = path.read_bytes()
    data = {
        "name": "demo.mp4",
        "project_id": pid,
        "size_bytes": len(content),
        "scope": "internal_original",
    }
    ticket = c.post("uploads", headers=owner, json=data).json()["id"]
    uri = f"uploads/{ticket}"
    headers = {**owner, "Content-Type": "video/mp4"}
    for _ in range(2):
        assert c.put(uri + "/content", headers=headers, content=content).status_code == 204
    result = c.post(uri + "/complete", headers=owner)
    assert result.status_code == 200, result.text
    asset = result.json()
    assert asset["duration_ms"] == 1000 and asset["scope"] == "internal_original"
    assert c.post(uri + "/complete", headers=owner).json() == asset
    assert c.put(uri + "/content", headers=headers, content=b"x" * len(content)).status_code == 409
    assert c.get("assets", params={"project_id": pid}, headers=owner).json() == [asset]
    assert c.get("assets/" + asset["id"], headers=guest).status_code == 404
    url = f"asset-versions/{asset['version_id']}/content"
    assert c.get(url, headers=guest).status_code == 404
    assert c.get(url, headers=owner).content == content


def test_cost_review_and_correction(workspace):
    c, owner, editor, name, pid, session = workspace
    base = f"projects/{pid}"
    c.put(base + "/members", json={"username": name, "role": "editor"}, headers=owner)
    c.put(base + "/cost-budget", headers=owner, json={"limit_cents": 900})
    entries = base + "/cost-entries"
    data = {"event_key": "a", "tool": "sample", "evidence": "invoice", "amount_cents": 500}
    row = c.post(entries, headers=editor, json=data).json()
    assert row["billing_status"] == "pending"
    assert row["amount_cents"] is None and row["reported_cents"] == 500
    summary = c.get(base + "/cost-summary", headers=owner).json()
    assert summary["confirmed_cents"] == 0 and summary["pending_count"] == 1
    review = f"cost-entries/{row['id']}/reconcile"
    body = {"request_key": "check", "expected_revision": 0, "amount_cents": 450, "reason": "bill"}
    assert c.post(review, headers=editor, json=body).status_code == 403
    assert c.post(review, headers=owner, json=body).json()["revision"] == 1
    assert c.post(review, headers=owner, json=body).json()["revision"] == 1
    assert c.post(review, headers=owner, json={**body, "amount_cents": 333}).status_code == 409
    body.update(request_key="correct", amount_cents=350, reason="receipt")
    assert c.post(review, headers=owner, json=body).status_code == 409
    body["expected_revision"] = 1
    assert c.post(review, headers=owner, json=body).json()["revision"] == 2
    assert c.post(entries, headers=editor, json=data).json()["amount_cents"] == 350
    summary = c.get(base + "/cost-summary", headers=editor).json()
    assert summary["confirmed_cents"] == 350 and summary["available_cents"] == 550
    assert summary["pending_count"] == 0
    with session() as db:
        events = list(
            db.scalars(
                select(AuditEvent)
                .where(
                    AuditEvent.target_id == UUID(row["id"]),
                    AuditEvent.action == "charge.reconciled",
                )
                .order_by(AuditEvent.created_at)
            )
        )
        assert [e.details["delta_cents"] for e in events] == [450, -100]
        assert events[1].details["before_cents"] == 450
        assert events[1].details["reason"] == "receipt"


def test_pending_blocks_new_reservations_until_reconciled(workspace):
    c, owner, guest, _, pid, session = workspace
    base = f"projects/{pid}"
    c.put(base + "/cost-budget", headers=owner, json={"limit_cents": 800})
    row = c.post(
        base + "/cost-entries",
        headers=owner,
        json={"tool": "external", "event_key": "bill-1", "evidence": "receipt pending"},
    ).json()
    with session() as db, db.begin():
        project = db.get(Project, UUID(pid))
        member = db.get(Member, (project.id, project.owner_id))
        with pytest.raises(HTTPException) as blocked:
            reserve(db, member, "new", 500)
        assert blocked.value.status_code == 409
    review = f"cost-entries/{row['id']}/reconcile"
    body = {
        "request_key": "verify",
        "amount_cents": 0,
        "expected_revision": 0,
        "reason": "free trial",
    }
    assert c.post(review, headers=guest, json=body).status_code == 404
    assert c.post(review, headers=owner, json={**body, "reason": " "}).status_code == 422
    assert c.post(review, headers=owner, json=body).json()["amount_cents"] == 0
    with session() as db, db.begin():
        project = db.get(Project, UUID(pid))
        member = db.get(Member, (project.id, project.owner_id))
        assert reserve(db, member, "new", 500).amount_cents == 500
