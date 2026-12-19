"""Only synthetic captures and locally generated frames."""

import csv
import io
import json
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import DBAPIError
from test_orchestrator import Flow
from test_orchestrator_runtime import INI, POSTGRES, seed
from test_orchestrator_runtime import isolated as isolated
from test_research import upload as upload

from app.integrations.tts_analytics.snapshot import MAX_BYTES, parse_snapshot


def sample():
    def video(vid, amount, clicks, ctor, finish, likes):
        return dict(
            id=vid,
            title="=1+1",
            creator=dict(creator_id=vid, nick_name=" @test"),
            products=[{"id": "7"}],
            views=4000,
            likes=likes,
            comments=0,
            shares=0,
            product_clicks=clicks,
            attributed_gmv=dict(amount=amount, currency="EUR"),
            ctor=ctor,
            video_finish_rate=finish,
            video_post_time="2026-01-02",
        )

    period = dict(start_date="2026-01-01", end_date="2026-01-02")
    return dict(
        market="DE",
        timezone="Europe/Berlin",
        dates=dict(start_date_ge="2026-01-01", end_date_lt="2026-02-01"),
        first_page=dict(
            total_count=15,
            videos=[
                video("11", "21.00000000000000000000001", 110, "0.25", "0.5", 0),
                video("12", "21.00", 100, "0.35", "0.2", 35),
                video("13", "0", 99, "0.5", "0.6", None),
            ],
        ),
        details=dict(videos=[dict(video_id="11", performance=dict(intervals=[period]))]),
    )


def test_precision_and_coverage():
    raw = json.dumps(sample()).replace('"21.00000000000000000000001"', "21.00000000000000000000001")
    meta, rows = parse_snapshot(raw)
    assert meta["has_more"] and meta["detail_status_json"] == {"ok": 1, "not_requested": 2}
    assert rows[0]["attributed_gmv_str"] == "21.00000000000000000000001"
    assert rows[0]["engagement_rate_str"] == "0" and rows[2]["engagement_rate_str"] is None
    for addon, status in [
        ({"details": None}, "unknown"),
        ({"details": {"videos": []}}, "empty"),
        ({"detail_error": True}, "failed"),
    ]:
        assert parse_snapshot(json.dumps(sample() | addon))[1][0]["detail_status"] == status


@pytest.mark.parametrize(
    "error",
    [
        "negative",
        "currency",
        "date",
        "repeat",
        "fraction",
        "overflow",
        "nan",
        "conflict",
        "window",
        "too_big",
    ],
)
def test_error(error):
    s = sample()
    r = s["first_page"]["videos"][1]
    if error == "negative":
        r["gmv"] = -1
    if error == "currency":
        r["gmv"] = {"amount": 1, "currency": "JPY"}
    if error == "date":
        s["dates"]["end_date_lt"] = "2026-01-01"
    if error == "repeat":
        r["id"] = "11"
    if error == "fraction":
        r["shares"] = 1.25
    if error == "overflow":
        r["views"] = 2**63
    if error == "nan":
        r["ctor"] = "NaN"
    if error == "conflict":
        s["details"]["videos"][0]["video"] = {"id": "14"}
    if error == "window":
        s["details"]["videos"][0]["performance"]["intervals"][0]["end_date"] = "2026-02-02"
    if error == "too_big":
        s["padding"] = "a" * MAX_BYTES
    with pytest.raises(ValueError):
        parse_snapshot(json.dumps(s))


def test_import_boards_and_g1(workspace):
    f = Flow(workspace)
    c, h = f.c, f.h
    root = f"projects/{f.pid}/analytics/tts"
    data = dict(request_id="im", snapshot_json=json.dumps(sample()), shop_label="合成一组")
    batch = f.post(root + "/import", data)
    for key in ("im", "im2"):
        assert f.post(root + "/import", data | {"request_id": key})["id"] == batch["id"]
    f.post(root + "/import", data | {"shop_label": "其他"}, 409)
    base = root + "/snapshots/" + batch["id"]
    assert c.get(base + "/boards", headers=f.guest).status_code == 404
    c.put(f"projects/{f.pid}/members", headers=h, json={"username": f.name, "role": "member"})
    f.post(root + "/import", data, 403, f.guest)
    with f.session() as db:

        def no_locks(statement):
            assert getattr(statement, "_for_update_arg", None) is None

        def before_execute(conn, clauseelement, *_):
            no_locks(clauseelement)

        engine = db.get_bind().engine
        event.listen(engine, "before_execute", before_execute)
        try:
            assert len(c.get(root + "/snapshots", headers=f.guest).json()) == 1
            result = c.get(base + "/boards", headers=f.guest).json()
        finally:
            event.remove(engine, "before_execute", before_execute)
    boards = result["boards"]
    assert result["summary"]["matched_count"] == 3
    assert result["cost"]["cost_per_accepted_cents"] is None
    assert [r["video_id"] for r in boards["ctor"]] == ["12", "11"]
    assert [
        boards[k][0]["video_id"] for k in ("attributed_gmv", "video_finish_rate", "engagement_rate")
    ] == ["11", "13", "12"]
    assert len(result["candidates"]) == 3
    assert "转化第2名" in boards_reason(result, "11")
    assert not c.get(base + "/boards?min_views=5000", headers=h).json()["candidates"]
    assert c.get(base + "/boards?top=51", headers=h).status_code == 422
    assert (
        c.get(base + "/boards?published_from=2026-03-01", headers=h).json()["summary"][
            "matched_count"
        ]
        == 0
    )
    assert c.get(base + "/boards?creator_id=12", headers=h).json()["summary"]["matched_count"] == 1
    sel = dict(request_id="pro", video_ids=["11"], filters=dict(product_id="7"))
    f.post(base + "/promote", sel, 403, f.guest)
    f.post(base + "/promote", sel | {"filters": {"min_views": 6000}}, 422)
    f.post(base + "/promote", sel | {"video_ids": ["11", "11"]}, 422)
    item = f.post(base + "/promote", sel)[0]
    assert f.post(base + "/promote", sel) == [item]
    f.post(base + "/promote", sel | {"video_ids": ["12"]}, 409)
    assert f.post(base + "/promote", sel | {"request_id": "again"}) == [item]
    assert len(c.get(f"projects/{f.pid}/research-items", headers=h).json()) == 1
    run = f.start(research_item_id=item, auto_advance=True)
    card = run["context_json"]["trend_validation"]
    assert card["FACT"]["tts"]["attributed_gmv"].endswith("00001")
    assert card["recommendation"] == "GO_PILOT" and run["current_gate"] == "G1"
    weak = f.post(base + "/promote", sel | {"video_ids": ["13"], "request_id": "weak"})[0]
    run = f.start(research_item_id=weak, auto_advance=True)
    assert run["context_json"]["trend_validation"]["recommendation"] == "HOLD_NEED_DATA"
    path = base + "/export-ids?video_ids=11&video_ids=12"
    assert c.get(path, headers=f.guest).status_code == 403
    assert c.get(path + "&min_views=5000", headers=h).status_code == 422
    raw = c.get(path, headers=h).content
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert len(rows) == 2 and rows[0]["authorization"] == "UNKNOWN"
    assert rows[1]["video_title"] == "'=1+1" and rows[1]["creator"].startswith("'")
    assert rows[0]["evidence_id"] == card["FACT"]["tts"]["evidence_id"]


def boards_reason(result, vid):
    return next(r["reason"] for r in result["candidates"] if r["video_id"] == vid)


def test_similarity(workspace, upload, monkeypatch):
    c, h, _, _, pid, _ = workspace
    one, two = upload("blue"), upload("green")
    assert len(one["dhash"]) == 16
    monkeypatch.setattr("app.assets.fingerprint", lambda path: None)
    three = upload("red")
    views = {r["id"]: r for r in c.get("assets", headers=h, params={"project_id": pid}).json()}
    assert views[one["id"]]["similar_asset_ids"] == [two["id"]]
    assert views[three["id"]]["similar_asset_ids"] == []


@pytest.mark.skipif(not POSTGRES, reason="PostgreSQL migration")
@pytest.mark.parametrize("kind", ["batch", "dhash"])
def test_roundtrip(isolated, kind):
    cfg = Config(INI)
    base, head = "0025_sorftime_two_pool", "0026_tts_analytics_boards"
    command.upgrade(cfg, base)
    uid, pid, _ = seed(isolated)
    command.upgrade(cfg, head)
    command.downgrade(cfg, base)
    assert "tts_snapshots" not in inspect(isolated).get_table_names()
    assert "dhash" not in {col["name"] for col in inspect(isolated).get_columns("asset_versions")}
    command.upgrade(cfg, head)
    args = dict(pid=pid, uid=uid, aid=uuid4(), up=uuid4(), vid=uuid4())
    with isolated.begin() as db:
        if kind == "batch":
            db.execute(
                text("""INSERT INTO tts_snapshots
            (id,project_id,actor_id,shop_label,market,currency,timezone,date_start,date_end,
            raw_sha256,loaded_count,has_more,detail_status_json,summary_json,created_at)
            VALUES (:vid,:pid,:uid,'test','IE','EUR','UTC',current_date,current_date+1,
            repeat('0',64),0,false,'{}','{}',now())"""),
                args,
            )
        else:
            db.execute(
                text("""INSERT INTO uploads
            (id,project_id,creator_id,name,scope,size_bytes,expires_at)
            VALUES (:up,:pid,:uid,'demo','internal_original',100,now())"""),
                args,
            )
            db.execute(
                text("""INSERT INTO assets (id,project_id,creator_id,name,scope)
            VALUES (:aid,:pid,:uid,'demo','internal_original')"""),
                args,
            )
            db.execute(
                text("""INSERT INTO asset_versions (id,asset_id,upload_id,storage_key,
            sha256,size_bytes,duration_ms,created_at,dhash)
            VALUES (:vid,:aid,:up,'test',repeat('a',64),100,1000,now(),repeat('0',16))"""),
                args,
            )
    with pytest.raises(DBAPIError, match="refused"):
        command.downgrade(cfg, base)


def test_same_video_refresh_preserves_offline_evidence(workspace):
    from uuid import UUID

    from app.harness.daily_automation import acquire
    from app.models import Member, ResearchItem

    f = Flow(workspace)
    root = f"projects/{f.pid}/analytics/tts"
    batch = f.post(
        root + "/import",
        dict(request_id="im", snapshot_json=json.dumps(sample()), shop_label="示例"),
    )
    path = root + "/snapshots/" + batch["id"] + "/promote"
    pid = UUID(f.pid)
    public = dict(
        source="sorftime",
        video_id="11",
        source_url="https://www.tiktok.com/@example/video/11",
        evidence_id="public11",
        observed_at="2026-02-01",
        pool="ranked",
    )

    def refresh():
        with f.session() as db, db.begin():
            member = db.get_one(Member, (pid, UUID(f.c.get("auth/me", headers=f.h).json()["id"])))
            _, rows = acquire(db, member, [public], "daily")
            return str(rows[0][0].id)

    item = refresh()
    for i in range(2):
        assert f.post(
            path, dict(request_id=f"p{i}", video_ids=["11"], filters={"product_id": "7"})
        ) == [item]
        assert refresh() == item
    with f.session() as db:
        metrics = db.get_one(ResearchItem, UUID(item)).metrics_json
        assert metrics["pool"] == "ranked" and metrics["tts"]["evidence_id"].endswith(":11")
        assert "sorftime" not in metrics["tts"]
    for market, expected in [("DE", "GO_PILOT"), ("FR", "HOLD_NEED_DATA")]:
        run = f.start(
            research_item_id=item, auto_advance=True, inputs={"trend": {"market": market}}
        )
        assert run["context_json"]["trend_validation"]["recommendation"] == expected


def test_fingerprint_distance_and_failure(monkeypatch):
    import subprocess
    from types import SimpleNamespace

    from app.integrations.tts_analytics.similarity import fingerprint, mark_similar

    def fail(*args, **kwargs):
        raise subprocess.TimeoutExpired("ffmpeg", 8)

    monkeypatch.setattr(subprocess, "run", fail)
    assert fingerprint("unused.mp4") is None
    assets = [
        SimpleNamespace(id=i, dhash=f"{code:016x}", similar_asset_ids=[])
        for i, code in enumerate([0, 255, 511])
    ]
    mark_similar(assets)
    assert assets[0].similar_asset_ids == [1]
    assert assets[1].similar_asset_ids == [0, 2]
