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
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core import database
from app.core.config import get_settings
from app.models import AnalysisRun, Reservation, now
from app.research import source_key

PREVIOUS = "0015_publishing"
REVISION = "0016_phase1_foundation"
SETTLEMENT = "0017_paid_settlement"
SNAPSHOT = "0018_publish_snapshot"
MEDIA = "0019_large_media"
INI = str(Path(__file__).resolve().parents[1] / "alembic.ini")


def test_phase1_sql_roundtrip():
    output = StringIO()
    cfg = Config(INI, output_buffer=output)
    command.upgrade(cfg, f"{PREVIOUS}:{REVISION}", sql=True)
    command.downgrade(cfg, f"{REVISION}:{PREVIOUS}", sql=True)
    command.upgrade(cfg, f"{REVISION}:{SETTLEMENT}", sql=True)
    command.downgrade(cfg, f"{SETTLEMENT}:{REVISION}", sql=True)
    command.upgrade(cfg, f"{SETTLEMENT}:{SNAPSHOT}", sql=True)
    command.downgrade(cfg, f"{SNAPSHOT}:{SETTLEMENT}", sql=True)
    command.upgrade(cfg, f"{SNAPSHOT}:{MEDIA}", sql=True)
    command.downgrade(cfg, f"{MEDIA}:{SNAPSHOT}", sql=True)
    sql = output.getvalue()
    assert "ADD COLUMN proxy_720" in sql and "DROP COLUMN proxy_720" in sql
    assert sql.count("TYPE BIGINT") >= 3
    assert "ADD COLUMN video_storage_key" in sql and "DROP COLUMN video_storage_key" in sql
    assert "ADD COLUMN run_kind" in sql and "DROP COLUMN estimated" in sql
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
        check_settlement_roundtrip(cfg, local, params)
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


def check_settlement_roundtrip(cfg, local, params):
    """Use the actual 0016 schema and an outstanding attempt, not a reconstructed entry key."""
    pid, uid, rid, cid = params["pid"], params["uid"], uuid4(), uuid4()
    with Session(local) as db, db.begin():
        for charge, key in [(cid, f"analysis:{rid}"), (uuid4(), "external:manual")]:
            db.execute(
                text(
                    "INSERT INTO cost_entries (id,project_id,actor_id,event_key,tool,evidence,"
                    "revision,created_at) VALUES (:cid,:pid,:uid,:key,'test','sample',0,now())"
                ),
                {**params, "cid": charge, "key": key},
            )
        common = dict(
            project_id=pid,
            creator_id=uid,
            name="sample.mp4",
            scope="reference_only",
            reference_url=params["url"],
        )
        from sqlalchemy import MetaData, Table

        aid, tid = uuid4(), uuid4()
        for name, values in [
            ("assets", dict(id=aid)),
            ("uploads", dict(id=tid, size_bytes=1, expires_at=now())),
        ]:
            table = Table(name, MetaData(), autoload_with=db.connection())
            db.execute(table.insert().values(**common, **values))
        hold = Reservation(project_id=pid, request_key=f"analysis:{rid}", amount_cents=50)
        db.add(hold)
        db.flush()
        # Insert against the actual 0016 columns, before 0019 introduces proxy_720.
        vid = uuid4()
        db.execute(
            text(
                "INSERT INTO asset_versions "
                "(id,asset_id,upload_id,storage_key,sha256,size_bytes,duration_ms,created_at) "
                "VALUES (:v,:a,:u,'sample',:sha,1,1000,now())"
            ),
            {"v": vid, "a": aid, "u": tid, "sha": "0" * 64},
        )
        db.add(
            AnalysisRun(
                id=rid,
                project_id=pid,
                actor_id=uid,
                request_key=uuid4(),
                skill_version="old",
                provider="sample",
                model="sample",
                reserve_cents=50,
                reservation_id=hold.id,
                charge_id=cid,
                status="needs_reconciliation",
                item_id=db.scalar(text("SELECT id FROM research_items LIMIT 1")),
                asset_version_id=vid,
                asset_sha256="0" * 64,
            )
        )
    command.upgrade(cfg, SETTLEMENT)
    command.upgrade(cfg, SNAPSHOT)
    with local.connect() as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == SNAPSHOT
    command.upgrade(cfg, MEDIA)
    with local.begin() as db:
        assert db.scalar(text("SELECT size_bytes FROM asset_versions")) == 1
        db.execute(text("UPDATE uploads SET size_bytes = 2147483648"))
        db.execute(text("UPDATE asset_versions SET size_bytes = 2147483648"))
    with pytest.raises(DBAPIError, match="Large media"):
        command.downgrade(cfg, SNAPSHOT)
    with local.begin() as db:
        db.execute(text("UPDATE uploads SET size_bytes = 1"))
        db.execute(text("UPDATE asset_versions SET size_bytes = 1, proxy_720 = '{}'"))
    with pytest.raises(DBAPIError, match="proxy metadata"):
        command.downgrade(cfg, SNAPSHOT)
    with local.begin() as db:
        db.execute(text("UPDATE asset_versions SET proxy_720 = NULL"))
    command.downgrade(cfg, SNAPSHOT)
    assert "proxy_720" not in {c["name"] for c in inspect(local).get_columns("asset_versions")}
    command.downgrade(cfg, SETTLEMENT)
    with local.connect() as db:
        assert "video_storage_key" not in {
            c["name"] for c in inspect(db).get_columns("publish_plans")
        }
    with local.begin() as db:
        rows = db.execute(text("SELECT event_key, run_kind, estimated FROM cost_entries")).all()
        assert set(rows) == {
            (f"analysis:{rid}", "analysis", False),
            ("external:manual", None, False),
        }
        db.execute(
            text("UPDATE cost_entries SET amount_cents=50, estimated=true WHERE id=:cid"),
            {"cid": cid},
        )
    with pytest.raises(DBAPIError, match="Reconcile estimated"):
        command.downgrade(cfg, REVISION)
    with local.begin() as db:
        db.execute(text("UPDATE cost_entries SET estimated=false WHERE id=:cid"), {"cid": cid})
    command.downgrade(cfg, REVISION)
    with local.connect() as db:
        assert (
            db.scalar(text("SELECT amount_cents FROM cost_entries WHERE id=:cid"), {"cid": cid})
            == 50
        )
        assert "estimated" not in {col["name"] for col in inspect(db).get_columns("cost_entries")}
