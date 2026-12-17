"""Check generated SQL everywhere and exercise 0015 data in a disposable PostgreSQL schema."""

import os
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core import database
from app.core.config import get_settings
from app.research import source_key

PREVIOUS = "0015_publishing"
REVISION = "0016_phase1_foundation"
INI = str(Path(__file__).resolve().parents[1] / "alembic.ini")


def test_phase1_sql_roundtrip():
    output = StringIO()
    cfg = Config(INI, output_buffer=output)
    command.upgrade(cfg, f"{PREVIOUS}:{REVISION}", sql=True)
    command.downgrade(cfg, f"{REVISION}:{PREVIOUS}", sql=True)
    sql = output.getvalue()
    for name in ("orchestrator_runs", "orchestrator_steps"):
        assert f"CREATE TABLE {name}" in sql and f"DROP TABLE {name}" in sql
    assert "ADD COLUMN pack_config JSONB" in sql and "DROP COLUMN pack_config" in sql


@pytest.mark.skipif(
    os.getenv("M1_TEST_POSTGRES") != "1", reason="requires migrated test PostgreSQL"
)
def test_phase1_migrates_existing_sources_and_protects_new_data(monkeypatch):
    settings = get_settings()
    assert settings.postgres_db.endswith("_test")
    schema = "phase1_" + uuid4().hex
    admin = database.make_engine()
    local = create_engine(
        settings.database_url, connect_args={"options": f"-csearch_path={schema}"}
    )
    monkeypatch.setattr(database, "make_engine", lambda: local)
    cfg = Config(INI)
    url = "https://example.invalid/x?z=1&UTM_source=a&a=3%2F4&a=0#demo"
    params = {"pid": uuid4(), "uid": uuid4(), "url": url}
    with admin.begin() as db:
        db.execute(CreateSchema(schema))
    try:
        with local.connect() as db:
            assert db.scalar(text("SELECT current_schema()")) == schema
        command.upgrade(cfg, PREVIOUS)
        with local.begin() as db:
            db.execute(
                text(
                    "INSERT INTO users (id, username, password_hash, active) "
                    "VALUES (:uid, 'example', 'unused', true)"
                ),
                params,
            )
            db.execute(
                text(
                    "INSERT INTO projects (id, owner_id, name, product, claims, forbidden) "
                    "VALUES (:pid, :uid, 'old', 'custom', '[]', '[]')"
                ),
                params,
            )
            for _ in range(2):
                db.execute(
                    text(
                        "INSERT INTO research_items "
                        "(id, actor_id, project_id, source_url, created_at) "
                        "VALUES (:id, :uid, :pid, :url, now())"
                    ),
                    {**params, "id": uuid4()},
                )
        command.upgrade(cfg, REVISION)
        with local.connect() as db:
            assert db.scalar(text("SELECT pack_config FROM projects")) == {}
            rows = db.execute(text("SELECT source_type, source_key FROM research_items")).all()
            assert rows == [("manual_url", source_key(url))] * 2
        command.downgrade(cfg, PREVIOUS)
        with local.connect() as db:
            assert db.scalars(text("SELECT source_url FROM research_items")).all() == [url, url]
            assert not inspect(db).has_table("orchestrator_runs")
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == PREVIOUS
        command.upgrade(cfg, REVISION)
        with local.begin() as db:
            db.execute(text("UPDATE research_items SET source_type='viral_pool'"))
        with pytest.raises(DBAPIError, match="Phase 1 data present"):
            command.downgrade(cfg, PREVIOUS)
        with local.connect() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == REVISION
            assert db.scalar(text("SELECT source_type FROM research_items")) == "viral_pool"
    finally:
        local.dispose()
        with admin.begin() as db:
            db.execute(DropSchema(schema, cascade=True))
        admin.dispose()
