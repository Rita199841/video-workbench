"""Offline acceptance: actual storage, FFmpeg and gate, no broker or provider needed."""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_daily_automation import morning as morning
from test_orchestrator_runtime import INI, POSTGRES, seed
from test_orchestrator_runtime import isolated as isolated
from test_track_a_flow import stock
from test_track_a_mix import plan as plan
from test_track_a_mix import routed as routed
from test_track_a_mix import track as track
from test_track_a_mix import upload as upload
from test_track_a_review import approval, selection, url

from app.daily_config import DailyAutomationConfig
from app.harness import daily_automation as daily
from app.harness import daily_mix, track_a_mix
from app.models import Asset, AssetVersion, TrackAMix, TrackARun
from app.models import DailyAutomationBatch as Batch
from app.workers.tasks import render_mix

AUTO = {"auto_track_a_mix": True, "daily_video_quota": 0}


def trial(morning, extra=False):
    api, process, _ = morning
    job = api("run", {"request_id": str(uuid4()), "allow_extra_slot": extra}, 202)
    return process(job["id"])


@pytest.mark.parametrize(
    "bad",
    [
        {"daily_mix_quota": 11},
        {"daily_mix_quota": -1},
        {"auto_track_a_mix": 1},
        {"asset_cooldown_days": 91},
        {"mix_audio_mode": "tts"},
        {"mix_template_strategy": "all"},
    ],
)
def test_config(bad):
    cfg = DailyAutomationConfig()
    assert not cfg.auto_track_a_mix and cfg.asset_cooldown_days == 7 and cfg.daily_mix_quota == 1
    with pytest.raises(ValidationError):
        DailyAutomationConfig(**bad)


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(daily, "_warm", lambda *args: [])

    def no_provider(*args):
        pytest.fail("A-only scheduler must not contact Sorftime")

    monkeypatch.setattr(daily, "_fetch", no_provider)


@pytest.mark.parametrize("mode", ["muted", "ugc_bed"])
def test_daily_real_mix(workspace, plan, morning, offline, mode):
    c, user, guest, name, pid, session = workspace
    api, process, calls = morning
    rid, _, body, queue, execute = plan
    api("config", AUTO | {"mix_audio_mode": mode, "sorftime_queries": ["offline"]})
    brief = trial(morning)
    assert len(queue) == 1, brief
    mid = str(queue[0])
    assert brief["latest"]["mix_queued"] == 1
    assert brief["pending_mixes"][0]["mix_id"] == mid
    assert not brief["pending"]
    assert not process(calls[0])["pending"] and len(queue) == 1
    assert not trial(morning, True)["latest"]["mix_queued"] and len(queue) == 1
    with session() as db:
        row = db.get_one(TrackAMix, queue[0])
        assert row.daily_batch_id == calls[0] and row.combo_fingerprint == daily_mix.fingerprint(
            body["shots"]
        )
        assert db.get_one(TrackARun, UUID(rid)).route == "A"
        assert not row.selected and not row.review_decision
        batch = db.get_one(Batch, calls[0])
        assert batch.summary_json["mix_ids"] == [mid]
    # A settings change after dispatch cannot change the planned sound.
    api("config", {})
    mix = execute(mid)
    assert mix["status"] == "waiting_review" and not mix["review_decision"], mix
    assert mix["generated_bed"] == (mode == "ugc_bed")
    assert c.get(url(mix, "video"), headers=user).content[4:8] == b"ftyp"
    assert api("brief")["history"][-1]["mix_waiting_review"] == 1
    assert (
        c.get(f"projects/{pid}/overview", headers=user).json()["track_a"]["mixes"]["waiting_review"]
        == 1
    )
    link = f"projects/{pid}/daily-automation/mixes/{mid}"
    assert c.get(link, headers=guest).status_code == 404
    c.put(f"projects/{pid}/members", headers=user, json={"username": name, "role": "member"})
    assert c.get(link, headers=guest).json()["run_id"] == rid
    assert c.get(link, headers=guest).json()["status"] == "waiting_review"
    assert c.post(url(mix, "select"), headers=user, json=selection(mix)).status_code == 409
    assert c.post(url(mix), headers=guest, json=approval(mix)).status_code == 403
    assert c.post(url(mix), headers=user, json=approval(mix)).status_code == 200
    assert not api("brief")["pending_mixes"]
    assert api("brief")["history"][-1]["mix_rendered"] == 1
    with session() as db:
        assert not db.get_one(TrackAMix, queue[0]).selected


def test_manual_history_not_rendered_again(workspace, routed, morning, offline):
    c, h, *_ = workspace
    path, body, queue, execute = routed
    v = c.post(path, headers=h, json=body).json()
    execute(v["id"])
    morning[0]("config", AUTO)
    brief = trial(morning)
    assert daily_mix.EXHAUSTED in brief["latest"]["warnings"]
    assert not brief["pending_mixes"] and len(queue) == 1


def test_cooldown_and_next_available_combination(
    workspace, morning, track, upload, offline, monkeypatch
):
    c, h, _, _, pid, session = workspace
    check, data = track
    inventory = [
        stock(upload(color, scope="licensed_editable", url=None)["version_id"])
        for color in ["red", "blue"]
    ]
    data["inventory"] = inventory
    data["segments"].append(data["segments"][0] | {"start_ms": 500})
    assert c.post(check, headers=h, json=data).json()["code"] == 0
    queue = []
    monkeypatch.setattr(track_a_mix, "enqueue", queue.append)
    morning[0]("config", AUTO | {"daily_mix_quota": 6})
    brief = trial(morning)
    assert len(queue) == 2, brief
    assert daily_mix.COOLDOWN in brief["latest"]["warnings"]
    assert daily_mix.EXHAUSTED in brief["latest"]["warnings"]
    with session() as db:
        versions = [db.get_one(TrackAMix, key) for key in queue]
        assert len({v.combo_fingerprint for v in versions}) == 2
        for v in versions:
            assert len({s["asset_version_id"] for s in v.shots}) == 2
            assert all(s["asset_version_id"] != data["asset_version_id"] for s in v.shots)
            assert v.combo_fingerprint == daily_mix.fingerprint(reversed(v.shots))
        hist = daily_mix.History(db, UUID(pid), 7)
        a, b = (UUID(x["asset_version_id"]) for x in inventory)
        hist.cold = {a}
        hist.counts[b] = 10
        hist.used.clear()
        options = [
            track_a_mix.SegmentOptions(slot=1, frames=12, category_code="SCN", candidates=[a, b])
        ]
        assert hist.choose(options)[0][0]["asset_version_id"] == str(b)
        hist.cold.clear()
        assert hist.choose(options)[0][0]["asset_version_id"] == str(a)


def test_beat_a_alone_queue_failure(workspace, plan, morning, offline, monkeypatch):
    _, _, _, _, _, session = workspace
    api, process, calls = morning
    api("config", AUTO | {"run_time_local": "00:00"})
    with session() as db:
        assert daily.scan(db) == 1 and daily.scan(db) == 0

    def broken(_):
        raise RuntimeError()

    monkeypatch.setattr(track_a_mix, "enqueue", broken)
    brief = process(calls[0])
    assert brief["latest"]["mix_failed"] == 1 and not brief["pending_mixes"]
    assert brief["failed_mixes"][0]["status"] == "failed"
    assert "队列不可用" in str(brief["latest"]["warnings"])
    assert render_mix.app.amqp.router.route({}, render_mix.name)["queue"].name == "track_a_mix"


def test_no_current_template(workspace, plan, track, morning, offline):
    c, h, *_ = workspace
    path, data = track
    data.update(request_key=str(uuid4()), previous_run_id=plan[0], inventory=[])
    assert c.post(path, headers=h, json=data).json()["code"] == 3
    morning[0]("config", AUTO)
    assert daily_mix.MISSING in trial(morning)["latest"]["warnings"] and not plan[3]


def test_mutated_scope(workspace, plan, morning, offline):
    *_, session = workspace
    with session() as db, db.begin():
        version = db.get_one(AssetVersion, UUID(plan[2]["shots"][0]["asset_version_id"]))
        db.get_one(Asset, version.asset_id).scope = "reference_only"
    morning[0]("config", AUTO)
    assert not trial(morning)["pending_mixes"] and not plan[3]


@pytest.mark.skipif(not POSTGRES, reason="PostgreSQL migration")
@pytest.mark.parametrize("field", ["daily_batch_id", "combo_fingerprint"])
def test_roundtrip_legacy_mix_and_protected_downgrade(isolated, field):
    cfg = Config(INI)
    base, head = "0026_tts_analytics_boards", "0027_daily_track_a_mix"
    command.upgrade(cfg, base)
    uid, pid, iid = seed(isolated)
    bid, rid, vid, aid, upload_id = (uuid4() for _ in range(5))
    with Session(isolated) as db, db.begin():
        common = dict(name="sample", project_id=pid, creator_id=uid, scope="reference_only")
        from sqlalchemy import MetaData, Table, update

        def historical(name):
            return Table(name, MetaData(), autoload_with=db.connection())

        db.execute(
            historical("uploads")
            .insert()
            .values(id=upload_id, **common, size_bytes=1, expires_at=datetime.now(UTC))
        )
        db.execute(historical("assets").insert().values(id=aid, **common))
        db.add(Batch(id=bid, project_id=pid, batch_date=date.today(), trigger_mode="manual"))
        db.flush()
        db.add(
            AssetVersion(
                id=vid,
                asset_id=aid,
                upload_id=upload_id,
                storage_key="demo",
                sha256="0" * 64,
                size_bytes=1,
                duration_ms=1000,
            )
        )
        db.flush()
        db.execute(
            historical("track_a_runs")
            .insert()
            .values(
                created_at=datetime.now(UTC),
                id=rid,
                actor_id=uid,
                item_id=iid,
                asset_version_id=vid,
                version=1,
                request_key=uuid4(),
                engine="local",
                media_hash="test",
                input_hash="test",
                inventory=[],
                segments=[],
                code=0,
                route="A",
            )
        )
        db.flush()
        db.execute(
            text("""INSERT INTO track_a_mixes
            (id,project_id,actor_id,run_id,version,request_key,input_hash,shots,frame_count,status,actual_frames,created_at)
            VALUES (:id,:pid,:uid,:rid,1,:id,'test','[]',30,'queued','[]',now())"""),
            dict(id=uuid4(), pid=pid, uid=uid, rid=rid),
        )
    command.upgrade(cfg, head)
    with isolated.connect() as db:
        assert db.execute(
            text("SELECT daily_batch_id, combo_fingerprint FROM track_a_mixes")
        ).one() == (None, None)
    command.downgrade(cfg, base)
    assert not {"daily_batch_id", "combo_fingerprint"} & {
        col["name"] for col in inspect(isolated).get_columns("track_a_mixes")
    }
    command.upgrade(cfg, head)
    value = bid if field == "daily_batch_id" else "1" * 64
    with Session(isolated) as db, db.begin():
        db.execute(update(TrackAMix).values({field: value}))
    with pytest.raises(DBAPIError, match="refused"):
        command.downgrade(cfg, base)
    with Session(isolated) as db:
        assert db.scalars(select(getattr(TrackAMix, field))).one() == value


def test_b_acquisition_failure_does_not_cancel_local_mix(plan, morning, monkeypatch):
    monkeypatch.setattr(daily, "_warm", lambda *args: [])
    monkeypatch.setattr(daily, "_fetch", lambda *args: ([], "未配置采集服务。"))
    morning[0](
        "config",
        {
            "enabled": True,
            "auto_track_a_mix": True,
            "daily_video_quota": 1,
            "fallback_mode": "fail",
        },
    )
    brief = trial(morning)
    assert brief["latest"]["acquisition_status"] == "failed"
    assert brief["latest"]["status"] == "degraded_ready"
    assert brief["latest"]["mix_queued"] == len(plan[3]) == 1
    assert not brief["pending"] and brief["latest"]["warnings"]


@pytest.mark.parametrize("strategy", ["rotate_ready", "latest_ready"])
def test_two_templates_and_dispatch_isolation(
    workspace, track, plan, morning, offline, upload, monkeypatch, strategy
):
    c, owner, _, _, pid, session = workspace
    # Give the newer template multiple possible combinations. A second slot
    # rotates to the older unused source only when rotation is enabled.
    ref = upload("yellow", url="https://example.org/second")
    item = next(
        r
        for r in c.get(f"projects/{pid}/research-items", headers=owner).json()
        if r["asset_version_id"] == ref["version_id"]
    )
    data = track[1] | dict(
        request_key=str(uuid4()),
        asset_version_id=ref["version_id"],
        inventory=[stock(s["asset_version_id"]) for s in plan[2]["shots"]],
        segments=[track[1]["segments"][0]],
    )
    result = c.post(f"research-items/{item['id']}/track-a", headers=owner, json=data).json()
    assert result["code"] == 0
    attempted = []

    def broker(mid):
        attempted.append(mid)
        return len(attempted) > 1

    monkeypatch.setattr(track_a_mix, "enqueue", broker)
    morning[0]("config", AUTO | dict(daily_mix_quota=2, mix_template_strategy=strategy))
    brief = trial(morning)
    assert (
        len(attempted) == 2 and brief["latest"]["mix_failed"] == brief["latest"]["mix_queued"] == 1
    ), brief
    assert brief["failed_mixes"][0]["run_id"] == result["id"]
    assert brief["pending_mixes"][0]["run_id"] == (
        plan[0] if strategy == "rotate_ready" else result["id"]
    )
    with session() as db:
        assert db.get_one(TrackAMix, attempted[1]).status == "queued"
