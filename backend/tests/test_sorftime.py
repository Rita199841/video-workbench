"""Synthetic video records and a loopback-only MCP test server."""

import json
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError
from test_daily_automation import morning as morning
from test_orchestrator_runtime import INI, POSTGRES, seed
from test_orchestrator_runtime import isolated as isolated

from app.core.config import get_settings
from app.daily_config import PoolPolicy
from app.harness.daily_automation import today
from app.integrations.viral_pool import MCPSorftimeClient, MockSorftimeClient, normalize_and_score
from app.integrations.viral_pool.client import DETAIL, MODES, TOOL, arguments, parse_results
from app.models import AuditEvent, ResearchItem


def sample(vid, views=6000, likes=300, days=2, **kwargs):
    return dict(
        video_id=str(vid),
        views=views,
        likes=likes,
        review_count=0,
        shares=0,
        publish_time=(today() - timedelta(days=days)).isoformat(),
        **kwargs,
    )


def test_score():
    data = [
        sample(10, observed_at=today().isoformat()),
        sample(11),
        sample(12, 4000, 1),
        sample(13, 95000, 200),
        sample(14, days=30),
        sample(15, views=200),
        sample(16, days=-1),
        sample(17, likes=None),
        sample(18, likes=-1),
        sample(19, likes="NaN"),
        sample(10, 1234, observed_at=(today() - timedelta(days=1)).isoformat()),
    ]
    policy = PoolPolicy(ranked_candidates=1, high_view_supplement=1)
    rows = normalize_and_score(data, policy=policy)
    a, b = rows[:2]
    assert len(rows) == 10 and a["video_id"] == "10" and b["video_id"] == "13"
    assert (a["pool"], b["pool"]) == ("ranked", "high_views")
    assert a["rank"] == b["rank"] == 1
    assert a["engagement_rate_percentile"] == pytest.approx(2.5 / 3)
    assert a["views_per_day_percentile"] == a["share_rate_percentile"] == 0.5
    assert a["score"] == pytest.approx(100 * (0.5 * 2.5 / 3 + 0.25))
    assert a["score"] == rows[2]["score"]
    assert "超出主榜名额" in rows[2]["reason"] and "超出补充名额" in rows[2]["reason"]
    assert "互动率低于" in rows[3]["reason"]
    assert "超出时间窗口" in rows[4]["reason"] and "播放不足" in rows[5]["reason"]
    assert all(r["reason"] and r["score"] is None for r in rows[4:])
    assert normalize_and_score([sample(1)])[0]["score"] == 50
    assert (
        normalize_and_score(
            [sample(1)], policy=PoolPolicy(ranked_candidates=0, high_view_supplement=0)
        )[0]["pool"]
        == "excluded"
    )


def test_private_file_and_host(tmp_path, monkeypatch, caplog):
    cfg = get_settings()
    base = "https://mcp.sorftime.com/tiktok"
    marker = "secret-marker"

    def set_url(url):
        monkeypatch.setattr(cfg, "sorftime_mcp_url", SecretStr(url))

    set_url(base + "?key=" + marker)
    assert MCPSorftimeClient().host == "mcp.sorftime.com"
    for prefix in (
        "http://mcp.sorftime.com/tiktok",
        base + "/",
        base + "2",
        "https://mcp.sorftime.com.attacker.example/tiktok",
        "https://user@mcp.sorftime.com/tiktok",
        "https://mcp.sorftime.com:443/tiktok",
        "https://example.org/tiktok",
        "http://169.254.169.254/mcp",
    ):
        set_url(prefix + "?key=" + marker)
        with pytest.raises(ValueError) as err:
            MCPSorftimeClient()
        assert marker not in str(err.value)
    for query in (
        "key=",
        "key= ",
        "key=x%20",
        "key=x&extra=2",
        "key=x&key=y",
        "key=x#",
        "key=x%0A",
        "a=x",
    ):
        set_url(base + "?" + query)
        with pytest.raises(ValueError):
            MCPSorftimeClient()
    for host in ["localhost", "127.20.3.4", "10.1.1.1", "192.168.3.2", "172.16.0.1"]:
        set_url("http://" + host + "/mcp")
        MCPSorftimeClient()
    p = tmp_path / "file"
    p.write_text(base + "?key=" + marker + "\n")
    monkeypatch.setattr(cfg, "sorftime_mcp_url_file", str(p))
    for mode in [0o644, 0o400, 0o700]:
        p.chmod(mode)
        with pytest.raises(ValueError):
            MCPSorftimeClient()
    p.chmod(0o600)
    client = MCPSorftimeClient()
    assert client.host == "mcp.sorftime.com"
    monkeypatch.setattr(client, "_send", Mock(side_effect=ValueError(marker)))
    with pytest.raises(ValueError) as exc:
        client.search("test", "GB", 1)
    assert marker not in str(exc.value) + caplog.text
    symlink = tmp_path / "link"
    symlink.symlink_to(p)
    monkeypatch.setattr(cfg, "sorftime_mcp_url_file", str(symlink))
    with pytest.raises(ValueError):
        MCPSorftimeClient()


def test_tools():
    for mode, (kind, field) in MODES.items():
        for key in ("name", field):
            schema = {
                "properties": {key: {}, "site": {"enum": ["301"]}, "page": {}, "query_type": {}}
            }
            assert arguments(TOOL, schema, "123", "US", mode, 1) == {
                "site": "301",
                "query_type": kind,
                key: "123",
                "page": 1,
            }
    assert (
        arguments(DETAIL, {"properties": {"video_id": {}, "site": {"enum": ["US"]}}}, "45", "301")[
            "site"
        ]
        == "US"
    )
    for note in ("暂无数据", "无数据", "No results found.", "no data available"):
        assert not parse_results({"content": [{"text": note}]})
    raw = {"video_id": 1, "author_recent_30_day_video_count": 21}
    assert (
        parse_results({"structuredContent": raw}, "1")[0]["author_recent_30day_video_count"] == 21
    )
    with pytest.raises(ValueError):
        parse_results({"structuredContent": raw}, "2")
    with pytest.raises(ValueError):
        parse_results({"content": [{"text": "billing failure"}]})


@pytest.fixture
def server(monkeypatch):
    events = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            events.append(req)
            method = req["method"]
            result = {}
            if self.path.startswith("/redirect"):
                self.send_response(302)
                self.send_header("Location", "/rejected")
                self.end_headers()
                return
            if method == "initialize":
                result = {"protocolVersion": "2025-06-18"}
            elif method == "tools/list":
                result = {
                    "tools": [
                        {
                            "name": name,
                            "inputSchema": {
                                "properties": {
                                    "site": {"enum": ["301"]},
                                    **{k: {} for k in fields},
                                }
                            },
                        }
                        for name, fields in [
                            (TOOL, ["query_type", "page", "name"]),
                            (DETAIL, ["video_id"]),
                        ]
                    ]
                }
            elif method == "tools/call":
                args = req["params"]["arguments"]
                assert args["site"] == "301"
                rows = (
                    [sample(args["video_id"])]
                    if "video_id" in args
                    else [sample(1), sample(2, 50000, 0), sample(3, 50), sample(1)]
                )
                result = {"structuredContent": {"records": rows}}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"id": req.get("id"), "result": result}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        t = Thread(target=http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        t.start()
        try:
            monkeypatch.setattr(
                get_settings(),
                "sorftime_mcp_url",
                SecretStr(f"http://127.0.0.1:{http.server_port}/mcp?key=secret-marker"),
            )
            monkeypatch.setattr(get_settings(), "sorftime_mcp_url_file", "")
            yield events
        finally:
            http.shutdown()
            t.join()


def test_loopback(server):
    client = MCPSorftimeClient()
    for mode, (kind, _) in MODES.items():
        assert len(client.search("123", "US", 1, mode)) == 4
        assert server[-1]["params"]["arguments"]["query_type"] == kind
    assert client.detail("42", "US")[0]["video_id"] == "42"
    assert server[-1]["params"]["name"] == DETAIL


def test_fetch(workspace, server):
    c, owner, guest, name, pid, session = workspace
    root = f"projects/{pid}"
    path = root + "/research/sorftime/"
    plan = dict(mode="product", queries=["123", " 123 "], pages=2)
    req = dict(plan, request_id="one", confirm_points=True)

    def submit(data, headers=owner):
        return c.post(path + "fetch", headers=headers, json=data)

    assert c.post(path + "preflight", headers=guest, json=plan).status_code == 404
    c.put(root + "/members", headers=owner, json={"username": name, "role": "member"})
    res = c.post(path + "preflight", headers=guest, json=plan).json()
    assert res["planned_points"] == 4 and res["planned_calls"] == 2 and res["configured"]
    assert res["queries"] == ["123"] and "secret" not in str(res)
    assert submit(req, guest).status_code == 403
    for bad in (
        {"queries": ["1E+13"]},
        {"confirm_points": False},
        {"confirm_points": 1},
        {"pages": 6},
        {"mode": "video_ids", "pages": 2},
        {"site": "https://localhost"},
        {"mode": "video_ids", "queries": ["-5"], "pages": 1},
        {"ranked_candidates": 51},
        {"url": "http://localhost/"},
    ):
        assert submit({**req, **bad}).status_code == 422
    assert not server
    response = submit(req)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["total"], body["ranked"], body["high_views"], body["excluded"], body["added"]) == (
        3,
        1,
        1,
        1,
        3,
    )
    assert body["returned_count"] == 8
    assert submit(req).json() == body
    assert submit(dict(req, pages=1)).status_code == 409
    assert len([r for r in server if r["method"] == "tools/call"]) == 2
    assert submit(dict(req, request_id="again", min_views=9000)).json()["added"] == 0
    active = c.get(root + "/research-items", headers=guest).json()
    assert len(active) == 3 and all(
        r["metrics_json"]["mode"] == "product" and r["evidence_id"] for r in active
    )
    assert all(r["metrics_json"]["pool"] != "ranked" for r in active)
    detail = dict(mode="video_ids", queries=["50", "51", "51"])
    assert c.post(path + "preflight", headers=owner, json=detail).json()["planned_points"] == 2
    assert submit(dict(detail, request_id="detail", confirm_points=True)).json()["total"] == 2
    with session() as db:
        assert all("secret-marker" not in str(e.details) for e in db.scalars(select(AuditEvent)))


def test_redirect_never_retries(workspace, server, monkeypatch):
    c, owner, _, _, pid, _ = workspace
    cfg = get_settings()
    monkeypatch.setattr(
        cfg,
        "sorftime_mcp_url",
        SecretStr(cfg.sorftime_mcp_url.get_secret_value().replace("/mcp", "/redirect")),
    )
    for status in (502, 409):
        r = c.post(
            f"projects/{pid}/research/sorftime/fetch",
            headers=owner,
            json=dict(request_id="r", mode="title", queries=["abc"], confirm_points=True),
        )
        assert r.status_code == status and "secret-marker" not in r.text
    assert len(server) == 1


def test_scheduled(workspace, morning):
    *_, session = workspace
    api, process, _ = morning
    api("config", dict(daily_video_quota=10, sorftime_queries=["foo"], sorftime_mode="tag"))
    client = MockSorftimeClient([sample(1), sample(2, 20000, 0), sample(3, 100)])
    result = process(api("run", {"request_id": "a"}, 202)["id"], client)
    assert client.calls[0][-1] == "tag"
    assert len(result["pending"]) == 2 and all(r["gate"] == "G1" for r in result["pending"])
    with session() as db:
        rows = list(db.scalars(select(ResearchItem)))
        assert {r.metrics_json["pool"] for r in rows} == {"ranked", "high_views", "excluded"}
        assert all(r.evidence_id and r.metrics_json["observed_at"] for r in rows)


@pytest.mark.skipif(not POSTGRES, reason="PostgreSQL migration")
@pytest.mark.parametrize("column", ["metrics_json", "evidence_id"])
def test_migration(isolated, column):
    cfg = Config(INI)
    base, head = "0024_agent_chat_memory", "0025_sorftime_two_pool"
    command.upgrade(cfg, base)
    _, _, old_id = seed(isolated)
    command.upgrade(cfg, head)
    with isolated.begin() as db:
        assert db.execute(
            text("SELECT metrics_json,evidence_id FROM research_items WHERE id=:id"), {"id": old_id}
        ).one() == (None, None)
    command.downgrade(cfg, base)
    assert column not in {col["name"] for col in inspect(isolated).get_columns("research_items")}
    command.upgrade(cfg, head)
    with isolated.begin() as db:
        db.execute(text(f"UPDATE research_items SET {column}='{{}}'"))
    with pytest.raises(DBAPIError, match="refused"):
        command.downgrade(cfg, base)


def test_parallel_submit(isolated, server):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from fastapi import HTTPException
    from sqlalchemy.orm import Session

    from app.models import Member
    from app.sorftime import SorftimeFetch, fetch

    if POSTGRES:
        command.upgrade(Config(INI), "head")
    uid, pid, _ = seed(isolated)
    ready = Barrier(2, timeout=10)
    data = SorftimeFetch(request_id="same", mode="title", queries=["test"], confirm_points=True)

    def submit(_):
        with Session(isolated) as db:
            member = db.get_one(Member, (pid, uid))
            ready.wait()
            try:
                result = fetch(data, db, member)
                db.commit()
                return result.total
            except HTTPException as exc:
                assert exc.status_code == 409
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert 3 in list(pool.map(submit, range(2)))
    assert sum(req["method"] == "tools/call" for req in server) == 1


def test_project_policy_and_unconfigured(workspace, monkeypatch):
    c, owner, _, _, pid, _ = workspace
    root = f"projects/{pid}"
    monkeypatch.setattr(get_settings(), "sorftime_mcp_url_file", "")
    monkeypatch.setattr(get_settings(), "sorftime_mcp_url", SecretStr(""))
    for policy in (
        {"min_engagement_rate": 1.01},
        {"published_within_days": 366},
        {"sorftime_mode": "product", "sorftime_queries": ["1e9"]},
        {"weights": {"engagement_rate": 0.1}},
    ):
        assert (
            c.put(root + "/daily-automation/config", headers=owner, json=policy).status_code == 422
        )
    r = c.put(
        root + "/daily-automation/config",
        headers=owner,
        json={"weights": {"engagement_rate": 0, "views_per_day": 1, "share_rate": 0}},
    )
    assert r.status_code == 200 and r.json()["min_views"] == 3000
    body = dict(mode="brand", queries=["synthetic"])
    path = root + "/research/sorftime/"
    assert not c.post(path + "preflight", headers=owner, json=body).json()["configured"]
    resp = c.post(
        path + "fetch", headers=owner, json=dict(body, confirm_points=True, request_id="a")
    )
    assert resp.status_code == 409
