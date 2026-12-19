"""All provider and queue boundaries are offline."""

from datetime import UTC, date, datetime, timedelta
from io import StringIO
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr, ValidationError
from sqlalchemy import event, func, inspect, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from test_orchestrator_runtime import INI, POSTGRES, seed
from test_orchestrator_runtime import isolated as isolated
from test_research import upload as upload
from test_video_analysis import analysis as analysis

from app.core.config import get_settings
from app.daily_config import DailyAutomationConfig
from app.harness import daily_automation as daily
from app.integrations.storage import LocalStorage
from app.integrations.viral_pool import MCPSorftimeClient, MockSorftimeClient, normalize_and_score
from app.integrations.viral_pool.client import TOOL, parse_results
from app.models import AuditEvent, OrchestratorRun, ResearchItem, Reservation
from app.models import DailyAutomationBatch as Batch
from app.workers.tasks import celery_app, generate_proxy


def test_scoring_and_mcp(monkeypatch):
    raw = [
        {
            "video_id": 12,
            "views": "1.5k",
            "publish_time": "2026-11-01",
            "review_count": 0,
            "shares": 0,
            "likes": 3,
        },
        {"video_id": 13, "views": 0, "publish_time": "2026-11-01"},
        {
            "video_id": 14,
            "views": 500,
            "likes": 0,
            "comments": 0,
            "shares": 0,
            "publish_time": "2026-11-02",
        },
        {"video_id": 15, "likes": 0},
        {"video_id": 12, "observed_at": "2026-11-02"},
        {"video_id": 16, "views": 2},
    ]
    result = normalize_and_score(raw, date(2026, 11, 4), DailyAutomationConfig(min_views=100))
    assert len(result) == 5
    a, b, c, d, e = result
    assert a["views_per_day"] == 500 and a["engagement_rate"] == 0.002 and a["viral_rank"] == 1
    assert b["engagement_rate"] == 0 and b["viral_rank"] == 2
    assert c["views_per_day"] == 0 and c["engagement_rate"] is None
    assert d["views_per_day"] is e["engagement_rate"] is d["viral_rank"] is None
    assert parse_results({"structuredContent": {"data": {"records": raw}}}) == raw
    assert parse_results({"content": [{"text": '{"data":[{"video_id":1}]}'}]}) == [{"video_id": 1}]
    cfg = get_settings()
    for url in ("https://8.8.8.8/", "http://169.254.169.254/", "http://user:x@localhost/"):
        monkeypatch.setattr(cfg, "sorftime_mcp_url", SecretStr(url))
        with pytest.raises(ValueError):
            MCPSorftimeClient()
    monkeypatch.setattr(cfg, "sorftime_mcp_url", SecretStr("http://127.0.0.1/mcp"))
    client = MCPSorftimeClient()
    rpc = Mock(
        side_effect=[
            {"protocolVersion": "2025-06-18"},
            None,
            {"tools": [{"name": TOOL}]},
            {"structuredContent": {"records": raw}},
        ]
    )
    monkeypatch.setattr(client, "_rpc", rpc)
    assert client.search("test", "GB", 2) == raw
    assert rpc.call_args.args[1] == {
        "name": TOOL,
        "arguments": {"name": "test", "query_type": 1, "site": "GB", "page": 2},
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"enabled": 1},
        {"run_time_local": "24:00"},
        {"daily_budget_cap_cents": -1},
        {"sorftime_queries": ["https://localhost/"]},
        {"daily_image_quota": 21},
        {"sorftime_pages": 0},
        {"sorftime_queries": ["a"] * 11},
        {"credential": "forbidden"},
        {"sorftime_site": "XX"},
    ],
)
def test_config(bad):
    with pytest.raises(ValidationError):
        DailyAutomationConfig(**bad)


@pytest.fixture
def morning(workspace, monkeypatch, tmp_path):
    c, user, _, _, pid, session = workspace
    path = f"projects/{pid}/daily-automation/"
    calls = []
    monkeypatch.setattr(daily, "send_batch", calls.append)

    def api(op, params=None, status=200):
        method = {"brief": "get", "config": "put"}.get(op, "post")
        r = c.request(method, path + op, headers=user, json=params)
        assert r.status_code == status, r.text
        return r.json()

    def process(bid, client=None):
        with session() as db:
            daily.execute(db, LocalStorage(tmp_path / "files"), UUID(str(bid)), client)
        return api("brief")

    return api, process, calls


def test_permissions(workspace, morning):
    c, owner, guest, name, pid, session = workspace
    api, _, _ = morning
    path = f"projects/{pid}/daily-automation/"
    assert c.get(path + "brief", headers=guest).status_code == 404
    assert not api("brief")["config"]["enabled"]
    api("config", {"sorftime_mcp_url": "https://example.org"}, 422)
    assert (
        c.patch(
            f"projects/{pid}",
            headers=owner,
            json={
                "pack_config": {"extensions": {"daily_automation": {"url": "https://example.org"}}}
            },
        ).status_code
        == 422
    )
    api("config", {"daily_video_quota": 4})
    assert c.get(f"projects/{pid}", headers=owner).json()["pack_config"]["conflicting_terms"]
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    with session() as db:
        bind = db.get_bind()
        reads = []

        def watch(conn, cursor, stmt, *args):
            reads.append(stmt)

        event.listen(bind, "before_cursor_execute", watch)
        try:
            assert c.get(path + "brief", headers=guest).status_code == 200
        finally:
            event.remove(bind, "before_cursor_execute", watch)
        assert reads and not any("FOR UPDATE" in stmt for stmt in reads)
    assert c.put(path + "config", headers=guest, json={}).status_code == 403
    assert c.post(path + "run", headers=guest, json={"request_id": "x"}).status_code == 403
    assert (
        c.post(
            path + "batch-approve",
            headers=guest,
            json={"request_id": "y", "items": [{"run_id": str(uuid4()), "step_id": str(uuid4())}]},
        ).status_code
        == 403
    )


def test_daily_prepares_once(workspace, morning, upload, monkeypatch):
    _, _, _, _, pid, session = workspace
    api, process, calls = morning
    upload("red")
    vid = upload("blue", scope="internal_original", url=None)["version_id"]
    proxy = Mock()
    monkeypatch.setattr(generate_proxy, "apply_async", proxy)
    api("config", {"enabled": True, "sorftime_queries": ["foo"], "daily_video_quota": 2})
    bid = api("run", {"request_id": "first"}, 202)["id"]
    assert api("run", {"request_id": "second"}, 202)["id"] == bid
    assert [str(i) for i in calls] == [bid]
    client = MockSorftimeClient(
        [
            {
                "video_id": i,
                "views": i * 1000,
                "likes": i * 10,
                "shares": 0,
                "review_count": 0,
                "publish_time": daily.today().isoformat(),
            }
            for i in (11, 12, 13, 11)
        ]
    )
    brief = process(bid, client)
    assert process(bid, client) == brief and len(client.calls) == 1
    assert brief["latest"]["new_research_count"] == 3
    assert len(brief["new_item_ids"]) == 3
    assert brief["latest"]["runs_created"] == 2
    assert brief["latest"]["proxies_queued"] == 1
    assert proxy.call_args.kwargs["args"][:2] == [pid, vid]
    assert len(brief["pending"]) == 2
    evidence = brief["pending"][0]["evidence"]["FACT"]["evidence"]
    assert "池内排名 1" in evidence and "互动率 1.00%" in evidence
    assert all(
        r["gate"] == "G1" and r["recommendation"] == "HOOK_INSPIRATION_ONLY"
        for r in brief["pending"]
    )
    extra = {"request_id": "extra", "allow_extra_slot": True}
    another = api("run", extra, 202)
    assert another["slot_index"] == 2 and api("run", extra, 202)["id"] == another["id"]
    api("run", dict(extra, allow_extra_slot=False), 409)
    brief = process(another["id"], client)
    assert brief["latest"]["runs_created"] == brief["latest"]["new_research_count"] == 0
    with session() as db:
        assert not db.scalar(select(Reservation))
        assert db.scalar(select(func.count()).select_from(OrchestratorRun)) == 2
        assert db.scalar(select(AuditEvent).filter_by(action="daily.finished"))
    items = [{"run_id": r["run_id"], "step_id": r["step_id"]} for r in brief["pending"]]
    items[1]["decision"] = "skip"
    items.append({"run_id": str(uuid4()), "step_id": str(uuid4())})
    req = {"request_id": "human", "items": items}
    outcome = api("batch-approve", req)
    assert [x["success"] for x in outcome] == [True, True, False]
    assert api("batch-approve", req) == outcome
    assert not api("brief")["pending"]


def test_beat_and_fallback(workspace, morning, monkeypatch):
    c, user, _, _, pid, session = workspace
    api, process, calls = morning
    config = {"enabled": True, "sorftime_queries": ["demo"]}
    api("config", config)
    c.post(
        f"projects/{pid}/research-items",
        headers=user,
        json={"source_type": "viral_pool", "source_url": "https://example.org/a"},
    )
    with session() as db, db.begin():
        db.scalar(select(ResearchItem)).metrics_json = {"pool": "ranked"}
    day = date(2026, 11, 4)
    monkeypatch.setattr(daily, "today", lambda: day)

    def tick(minute):
        with session() as db:
            return daily.scan(
                db, datetime(2026, 11, 3, 22, 59, tzinfo=UTC) + timedelta(minutes=minute)
            )

    assert not tick(0)
    assert tick(1) == 1
    assert not tick(1)
    r = process(calls[0], MockSorftimeClient(error=TimeoutError("private")))
    assert r["latest"]["status"] == "degraded_ready" and r["latest"]["runs_created"] == 1
    assert "private" not in str(r) and r["latest"]["warnings"]
    for mode, status in [("fail", "failed"), ("skip_research", "skipped")]:
        api("config", dict(config, fallback_mode=mode))
        row = api("run", {"request_id": mode, "allow_extra_slot": True}, 202)
        assert (
            process(row["id"], MockSorftimeClient(error=TimeoutError()))["latest"]["status"]
            == status
        )
    for job, queue in [
        ("daily.scan", "video-workbench"),
        ("daily.prepare", "video-workbench"),
        ("media_proxy.execute", "track_a_mix"),
    ]:
        name = "video_workbench." + job
        assert (
            name in celery_app.tasks
            and celery_app.amqp.router.route({}, name)["queue"].name == queue
        )


def test_daily_budget_and_explicit_authorization(workspace, analysis, morning):
    c, user, _, _, pid, session = workspace
    api, process, _ = morning
    with session() as db, db.begin():
        db.scalar(select(ResearchItem)).source_type = "viral_pool"
        db.scalar(select(ResearchItem)).metrics_json = {"pool": "high_views"}
    api("config", {"daily_budget_cap_cents": 99})
    entry = process(api("run", {"request_id": "one"}, 202)["id"])["pending"][0]

    def approve(row, key, **kwargs):
        return api(
            "batch-approve",
            {
                "request_id": key,
                "items": [
                    {
                        "run_id": row["run_id"],
                        "gate": row["gate"],
                        "step_id": row["step_id"],
                        **kwargs,
                    }
                ],
            },
        )[0]

    assert not approve(entry, "low")["success"]
    api("config", {"daily_budget_cap_cents": 100})
    assert approve(entry, "yes")["success"]
    assert not analysis[2]
    path = f"projects/{pid}/orchestrator/runs/{entry['run_id']}"
    assert (
        c.post(path + "/advance", json={"request_id": "advance"}, headers=user).json()[
            "current_gate"
        ]
        == "BUDGET"
    )
    row = api("brief")["pending"][0]
    assert not approve(row, "no-auth")["success"]
    auth = {"step_id": row["step_id"], "reserve_cents": 100, "allow_external": True}
    api("config", {"daily_budget_cap_cents": 0})
    assert (
        c.post(
            path + "/gates/resolve",
            headers=user,
            json={
                "request_id": "single",
                "decision": "approve",
                "gate": "BUDGET",
                "authorization": auth,
            },
        ).status_code
        == 409
    )
    api("config", {"daily_budget_cap_cents": 100})

    def limit(amount):
        return c.put(f"projects/{pid}/cost-budget", headers=user, json={"limit_cents": amount})

    assert limit(99).status_code == 200
    assert not approve(row, "low-total", authorization=auth)["success"]
    assert not analysis[2]
    limit(500)
    assert approve(row, "confirm", authorization=auth)["success"]
    assert len(analysis[2]) == 1 and not analysis[3].called
    assert api("brief")["remaining_daily_cents"] == 0
    api("config", {"daily_budget_cap_cents": 500})
    assert api("brief")["remaining_daily_cents"] == 400
    analysis[3].return_value = (analysis[3].return_value[0], {"amount_cents": 130})
    analysis[4](str(analysis[2][0]))
    assert api("brief")["remaining_daily_cents"] == 370


def test_offline_migration():
    cfg = Config(INI, output_buffer=StringIO())
    command.upgrade(cfg, "0020_orchestrator_runtime:0022_daily_automation", sql=True)
    command.downgrade(cfg, "0022_daily_automation:0020_orchestrator_runtime", sql=True)
    assert "uq_daily_batch" in cfg.output_buffer.getvalue()


@pytest.mark.skipif(not POSTGRES, reason="PostgreSQL migration only")
def test_batch_migration(isolated):
    cfg = Config(INI)
    base, head = "0020_orchestrator_runtime", "0022_daily_automation"
    command.upgrade(cfg, head)
    command.downgrade(cfg, base)
    assert "daily_automation_batches" not in inspect(isolated).get_table_names()
    command.upgrade(cfg, head)
    uid, pid, _ = seed(isolated)

    def insert():
        with Session(isolated) as db, db.begin():
            db.add(
                Batch(actor_id=uid, project_id=pid, batch_date=date.today(), trigger_mode="manual")
            )

    insert()
    with pytest.raises(IntegrityError):
        insert()
    with pytest.raises(DBAPIError, match="Downgrade refused"):
        command.downgrade(cfg, "0021_render_edits")


def test_simultaneous_claim(isolated):
    from concurrent.futures import ThreadPoolExecutor

    from app.models import Member

    if POSTGRES:
        command.upgrade(Config(INI), "head")
    uid, pid, _ = seed(isolated)

    def submit(key):
        with Session(isolated) as db, db.begin():
            member = db.get_one(Member, (pid, uid))
            batch, created = daily.claim(db, member, daily.today(), request_id=key)
            return batch.id, created

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(submit, ["first", "other", "first"]))
    assert len({bid for bid, _ in rows}) == 1
    assert sum(created for _, created in rows) == 1

    def consume(bid):
        with Session(isolated) as db:
            daily.execute(db, None, bid, MockSorftimeClient())

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(consume, [bid for bid, _ in rows]))
    with Session(isolated) as db:
        assert len(list(db.scalars(select(AuditEvent).filter_by(action="daily.started")))) == 1
        assert len(list(db.scalars(select(AuditEvent).filter_by(action="daily.finished")))) == 1


def test_normalized_dedup_and_history(workspace, morning):
    c, user, _, _, pid, session = workspace
    api, process, _ = morning
    path = f"projects/{pid}/research-items"
    url = "https://example.org/post?a=1&utm_medium=x"
    assert c.post(path, headers=user, json={"source_url": url}).is_success
    api("config", {"sorftime_queries": ["demo"], "daily_video_quota": 1})
    data = [
        {"source_url": "https://example.org/post?a=1", "video_id": 21},
        {"source_url": "https://example.org/other", "video_id": 22},
        {"source_url": "https://example.org/other#share", "video_id": 23},
    ]
    bid = api("run", {"request_id": "a"}, 202)["id"]
    for item in data:
        item.update(
            views=4500, likes=200, comments=5, shares=6, publish_time=daily.today().isoformat()
        )
    brief = process(bid, MockSorftimeClient(data))
    assert brief["latest"]["new_research_count"] == 1
    assert len(c.get(path, headers=user).json()) == 2
    with session() as db, db.begin():
        db.get_one(Batch, UUID(bid)).batch_date = daily.today() - timedelta(days=7)
    brief = api("brief")
    assert not brief["history"] and not brief["new_item_ids"] and brief["pending"]
    other = api("run", {"request_id": "b"}, 202)["id"]
    assert not process(other, MockSorftimeClient(data))["latest"]["runs_created"]


def test_stale_worker_and_proxy_failure(workspace, morning, upload, monkeypatch):
    _, _, _, _, _, session = workspace
    api, process, _ = morning
    upload("red", scope="internal_original", url=None)
    monkeypatch.setattr(generate_proxy, "apply_async", Mock(side_effect=OSError("offline")))
    bid = api("run", {"request_id": "worker"}, 202)["id"]
    with session() as db, db.begin():
        row = db.get_one(Batch, UUID(bid))
        row.status = "running"
        row.summary_json = {"lease": "not exposed"}
    active = process(bid)
    assert active["latest"]["status"] == "running" and "not exposed" not in str(active)
    with session() as db, db.begin():
        db.get_one(Batch, UUID(bid)).updated_at = datetime.now(UTC) - timedelta(minutes=11)
    brief = process(bid)
    assert brief["latest"]["proxies_failed"] == 1
    assert brief["latest"]["proxies_ready"] == 0
    assert brief["latest"]["status"] == "degraded_ready"
    assert any("代理队列不可用" in warning for warning in brief["latest"]["warnings"])
