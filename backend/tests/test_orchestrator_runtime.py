"""Production DDL round trip and independent transactions contending for one command."""

import os
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import BackgroundTasks
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core import database
from app.core.config import get_settings
from app.harness.orchestration_inputs import Command, Create
from app.harness.orchestration_services import Services
from app.harness.orchestrator import apply
from app.models import Member, OrchestratorRun, OrchestratorStep, Project, ResearchItem, User

BASE = "0019_large_media"
HEAD = "0020_orchestrator_runtime"
INI = str(Path(__file__).resolve().parents[1] / "alembic.ini")
POSTGRES = os.getenv("M1_TEST_POSTGRES") == "1"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    if not POSTGRES:
        engine = create_engine(f"sqlite:///{tmp_path / 'concurrency.db'}")
        database.Base.metadata.create_all(engine)
        yield engine
        engine.dispose()
        return
    settings = get_settings()
    assert settings.postgres_db.endswith("_test")
    schema = "runtime_" + uuid4().hex
    admin = database.make_engine()
    with admin.begin() as db:
        db.execute(CreateSchema(schema))
    local = create_engine(
        settings.database_url, connect_args={"options": f"-csearch_path={schema}"}
    )
    monkeypatch.setattr(database, "make_engine", lambda: local)
    try:
        with local.connect() as db:
            assert db.scalar(text("select current_schema()")) == schema
        yield local
    finally:
        local.dispose()
        with admin.begin() as db:
            db.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def seed(engine):
    uid, pid, item = uuid4(), uuid4(), uuid4()
    with Session(engine) as db, db.begin():
        db.add(User(id=uid, username="operator", password_hash="synthetic"))
        db.flush()
        db.add(
            Project(id=pid, name="offline", product="test", owner_id=uid, claims=[], forbidden=[])
        )
        db.flush()
        db.add(Member(project_id=pid, user_id=uid, role="editor"))
        # Some migration tests intentionally stop before the optional 0025 columns.
        db.execute(
            ResearchItem.__table__.insert().values(
                id=item,
                project_id=pid,
                actor_id=uid,
                source_key="synthetic",
                source_url="https://example.org/demo",
            )
        )
    return uid, pid, item


def test_offline_sql_roundtrip():
    out = StringIO()
    cfg = Config(INI, output_buffer=out)
    command.upgrade(cfg, f"{BASE}:{HEAD}", sql=True)
    command.downgrade(cfg, f"{HEAD}:{BASE}", sql=True)
    assert "uq_orchestrator_request" in out.getvalue()
    assert "DROP TABLE orchestrator_planner_attempts" in out.getvalue()


@pytest.mark.skipif(not POSTGRES, reason="PostgreSQL-only Alembic migration")
def test_roundtrip_and_protected_downgrade(isolated):
    cfg = Config(INI)
    command.upgrade(cfg, BASE)
    uid, pid, _ = seed(isolated)
    rid = uuid4()
    with isolated.begin() as db:
        db.execute(
            text("""INSERT INTO orchestrator_runs
        (id,project_id,created_by,status,goal,pack_snapshot,context_json,created_at,updated_at)
        VALUES (:rid,:pid,:uid,'pending','legacy','{}','{}',now(),now())"""),
            {"rid": rid, "pid": pid, "uid": uid},
        )
    command.upgrade(cfg, HEAD)
    with Session(isolated) as db:
        assert db.get_one(OrchestratorRun, rid).status == "planned"
    command.downgrade(cfg, BASE)
    assert "request_key" not in {
        c["name"] for c in inspect(isolated).get_columns("orchestrator_runs")
    }
    command.upgrade(cfg, HEAD)
    with isolated.begin() as db:
        db.execute(
            text("UPDATE orchestrator_runs SET request_key='runtime' WHERE id=:id"), {"id": rid}
        )
    with pytest.raises(DBAPIError, match="Downgrade refused"):
        command.downgrade(cfg, BASE)
    with Session(isolated) as db:
        assert db.get_one(OrchestratorRun, rid).request_key == "runtime"


def test_concurrent_request_ids_and_db_constraints(isolated):
    if POSTGRES:
        # Live ORM execution must run against the current schema.
        command.upgrade(Config(INI), "head")
    uid, pid, item = seed(isolated)
    barrier = Barrier(2, timeout=10)

    def submit(op, body, rid=None):
        with Session(isolated) as db, db.begin():
            member = db.get_one(Member, (pid, uid))
            svc = Services(db, member, None, None, BackgroundTasks())
            barrier.wait()
            return apply(svc, op, body, rid)

    create = Create(goal="demo", track="b", research_item_id=item, request_id="same")
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda _: submit("create", create), range(2)))
        assert a == b
        cmd = Command(request_id="advance")
        assert list(pool.map(lambda _: submit("advance", cmd, a), range(2))) == [a, a]
    with Session(isolated) as db:
        assert db.scalar(select(func.count()).select_from(OrchestratorRun)) == 1
        assert db.scalar(select(func.count()).select_from(OrchestratorStep)) == 5
        assert db.get_one(OrchestratorRun, a).current_gate == "G1"
    for table in ("orchestrator_runs", "orchestrator_steps"):
        with pytest.raises(IntegrityError), isolated.begin() as db:
            db.execute(text(f"UPDATE {table} SET status='invalid'"))
