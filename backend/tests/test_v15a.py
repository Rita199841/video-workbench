"""Local synthetic fixtures only. No provider credentials, public requests or phones."""

import json
import shutil
import subprocess
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import inspect, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_daily_automation import morning as morning
from test_draftpilot_schedule import PHONE
from test_orchestrator_runtime import INI, POSTGRES, seed
from test_orchestrator_runtime import isolated as isolated
from test_publishing import analysis as analysis
from test_publishing import (
    approval,
    confirm,
    get,
    post,
    request,
    schedule,
    select_title,
    selection,
    url,
)
from test_publishing import draft as draft
from test_publishing import locked as locked
from test_publishing import selected_b as selected_b
from test_publishing import setup_story as setup_story
from test_publishing import story as story
from test_research import upload as upload

from app import assets, downloads
from app.core.config import get_settings
from app.harness import track_a_mix
from app.integrations import tokfetch
from app.integrations.track_a.assignment import Clip, allocate
from app.main import app
from app.models import ResearchDownload, ResearchItem, TrackAMix
from app.workers.tasks import celery_app, download_reference


@pytest.mark.parametrize("count", [1, 8, 20, 60])
def test_matching(count):
    lines = [
        SimpleNamespace(
            start_ms=i * 1000, end_ms=i * 1000 + 1000, slot=i + 1, need_ms=750, category_code="X"
        )
        for i in range(count)
    ]
    stock = [Clip(uuid4(), uuid4(), "P", "X" if i % 2 == 0 else "Y", 750) for i in range(count)]
    stock.extend([Clip(uuid4(), uuid4(), "P", "X", 749), Clip(uuid4(), uuid4(), "Q", "X", 2000)])
    choices = allocate(lines, stock, "P", {"X": ["Y"]}, set())
    assert len({v[0] for v in choices}) == count
    assert sum(s.match_source == "exact" for s in lines) == (count + 1) // 2
    assert sum(s.match_source == "fallback" for s in lines) == count // 2
    stock[0] = Clip(uuid4(), stock[0].asset, "P", "X", 749)
    assert sum(map(bool, allocate(lines, stock, "P", {"X": ["Y"]}, set()))) == count - 1
    assert any(s.match_source == "missing" and "缺料" in s.reason for s in lines)
    stock.append(Clip(uuid4(), uuid4(), "common", "Z", 1000))
    assert all(allocate(lines, stock, "P", {"X": ["Y"]}, set()))


def reader(workspace):
    c, owner, guest, name, pid, _ = workspace
    c.put(
        f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"}
    ).raise_for_status()
    return guest


def generate(path):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=96x160:r=30:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )


def reference(c, h, pid, path):
    generate(path)
    data = dict(
        project_id=pid,
        reference_url="https://example.invalid/reference",
        scope="reference_only",
        name="sample.mp4",
        size_bytes=path.stat().st_size,
    )
    ticket = post(c, h, "uploads", data, 201)["id"]
    c.put(
        f"uploads/{ticket}/content",
        headers={**h, "Content-Type": "video/mp4"},
        content=path.read_bytes(),
    ).raise_for_status()
    return post(c, h, f"uploads/{ticket}/complete", {})


@pytest.fixture
def batch(workspace, tmp_path, monkeypatch, upload):
    c, h, _, _, pid, session = workspace
    src = reference(c, h, pid, tmp_path / "sound.mp4")
    listing = f"projects/{pid}/research-items"
    item = get(c, h, listing)[0]
    base = f"research-items/{item['id']}/track-a"
    catalog = f"projects/{pid}/asset-catalog"
    csv = "\ufeffcategory_cn,category_code,scope,notes\n示例,X,sku,\n补充,Y,common,\n"
    cfg = post(
        c,
        h,
        catalog + "/import",
        dict(
            category_map_csv=csv, product_catalog={"P": "示例"}, category_fallback_map={"X": ["Y"]}
        ),
    )
    assert get(c, h, catalog) == cfg
    for color in ("royalblue", "cyan"):
        asset = upload(color, scope="licensed_editable", url=None)
        c.patch(
            f"assets/{asset['id']}/classification",
            headers=h,
            json=dict(product_code="P", category_code="X"),
        ).raise_for_status()
    assert len(get(c, h, f"assets?project_id={pid}&product_code=P&category_code=X")) == 2
    assert get(c, h, f"assets/summary?project_id={pid}&product_code=P")[0]["categories"] == {"X": 2}
    settings = dict(synthesis_mode="voiceover_first", category_code="X")
    voice = post(
        c, h, base + "/draft", dict(**settings, srt="1\n00:00:00,000 --> 00:00:01,000\nOne")
    )
    assert voice == post(
        c, h, base + "/draft", dict(**settings, sentences_json='[{"start":0,"end":1,"text":"One"}]')
    )
    visual = post(c, h, base + "/draft", dict(synthesis_mode="visual_first", category_code="X"))
    assert len(visual["segments"]) == 1
    payload = dict(
        request_key=str(uuid4()),
        previous_run_id=None,
        product_code="P",
        asset_version_id=src["version_id"],
        segments=voice["segments"],
    )
    invalid = dict(payload, inventory=[dict(asset_version_id=src["version_id"], category_code="X")])
    assert c.post(base, headers=h, json=invalid).status_code in (409, 422)
    run = post(c, h, base, payload)
    assert run["segments"][0]["match_source"] == "exact"
    rid = run["id"]
    post(c, h, f"{base}/{rid}/route", dict(route="A"))
    assert get(c, h, listing)[0]["recommended_mode"] == "mix"
    scripts = get(c, h, f"assets/scripts?project_id={pid}&source=track_a&search=One")
    assert scripts["total"] == 1 and scripts["items"][0]["run_id"] == rid
    queued = []
    monkeypatch.setattr(track_a_mix, "enqueue", queued.append)
    path = f"track-a/runs/{rid}/mixes/batch"
    data = request(
        count=3, voice_source="reference_audio", synthesis_mode="voiceover_first", product_code="P"
    )
    result = post(c, h, path, data, 202)
    assert result["generated"] == 2 and result["reason"] and len(queued) == 2
    assert post(c, h, path, data, 202) == result and len(queued) == 2
    assert c.post(path, headers=h, json=dict(data, count=2)).status_code == 409
    with session() as db:
        assert len(set(db.scalars(select(TrackAMix.combo_fingerprint)))) == 2
    for mid in queued:
        with session() as db:
            track_a_mix.execute(db, app.dependency_overrides[assets.storage](), mid)
    rows = get(c, h, f"track-a/{rid}/mixes")["items"]
    assert all(r["status"] == "waiting_review" for r in rows), rows
    return rows


def test_reference_audio_and_batch(batch, workspace, tmp_path):
    c, h, *_ = workspace
    path = tmp_path / "result.mp4"
    path.write_bytes(c.get(f"track-a/mixes/{batch[0]['id']}/video", headers=h).content)
    streams = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-of", "json", "-show_streams", str(path)]
        )
    )["streams"]
    assert {s["codec_type"] for s in streams} == {"video", "audio"}
    v = next(s for s in streams if s["codec_type"] == "video")
    assert (v["width"], v["height"], v["r_frame_rate"], v["nb_frames"]) == (
        1080,
        1920,
        "30/1",
        "30",
    )
    rgb = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-vf",
            "scale=1:1",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert len(rgb) == 90 and all(rgb[i + 2] > rgb[i] + 80 for i in range(0, len(rgb), 3))
    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-f", "s16le", "-"]
    )
    assert any(pcm)


@pytest.mark.parametrize(
    "bad",
    [
        "file:///tmp/x",
        "http://[::1]/",
        "http://127.1",
        "http://2130706433",
        "http://0x7f000001",
        "http://192.168.0.2",
        "https://a.invalid/%252e%252e/file",
        "http://10.1.2.3",
        "https://user@host.invalid/",
        "http://169.254.169.254",
    ],
)
def test_bad_source(bad):
    with pytest.raises(ValueError):
        tokfetch.validate_url(bad)


def test_downloader(workspace, tmp_path, monkeypatch):
    c, h, _, _, pid, session = workspace
    guest = reader(workspace)
    queued = []
    monkeypatch.setattr(downloads, "dispatch", lambda _, jid: queued.append(jid))
    assert celery_app.amqp.router.route({}, download_reference.name)["queue"].name == "track_a_mix"
    path = "research/download"
    data = request(project_id=pid, url="https://example.invalid/source")
    assert c.post(path, headers=guest, json=data).status_code == 403
    assert c.post(path, headers=h, json=dict(data, url="http://localhost/a")).status_code == 422
    file = tmp_path / "fixture.mp4"
    generate(file)
    tagged = tmp_path / "tagged.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(file),
            "-c",
            "copy",
            "-metadata",
            "title=other",
            str(tagged),
        ],
        check=True,
    )
    with pytest.raises(ValueError):
        tokfetch.inspect_file(file, 10, 10)
    with pytest.raises(ValueError):
        tokfetch.inspect_file(file, 1000000, 0)
    with pytest.raises(PermissionError):
        tokfetch.guard("socket.connect", (None, ("127.0.0.1", 443)))

    def offline(download):
        job = post(c, h, path, data, 202)
        assert post(c, h, path, data, 202) == job and len(queued) == 1
        with session() as db:
            downloads.execute(
                db, app.dependency_overrides[assets.storage](), queued.pop(), download
            )
        data["request_id"] = str(uuid4())
        return get(c, guest, path + "s/" + job["id"])

    first = offline(lambda _, out, cap: shutil.copy(file, out))
    assert first["status"] == "succeeded" and first["metadata_json"]["has_audio"]
    data["research_item_id"] = first["research_item_id"]
    for src, kind in [(file, "sha256"), (tagged, "dhash")]:
        result = offline(lambda _, out, cap, src=src: shutil.copy(src, out))
        assert result["metadata_json"]["reused_by"] == kind
        assert result["asset_id"] == first["asset_id"]
    assert offline(lambda _, out, cap: out.symlink_to(file))["status"] == "failed"
    assert (
        offline(lambda _, out, cap: out.write_bytes(file.read_bytes()[:64]))["status"] == "failed"
    )
    assert len(get(c, h, path + "s?project_id=" + pid)) == 5
    rows = get(c, h, "assets?project_id=" + pid)
    assert len(rows) == 1 and rows[0]["scope"] == "reference_only"


def test_objective(workspace, upload):
    c, h, _, _, pid, session = workspace
    base = f"projects/{pid}/research-items"
    upload("purple", scope="licensed_editable", url=None)
    for index, (gmv, orders, views, score) in enumerate(
        [("2", 10, 500, 100), ("10", 0, 80, 0), ("10", 1, 6, 3), (None, None, 9000, 99)]
    ):
        item = post(c, h, base, dict(source_url=f"https://example.invalid/{index}"))
        with session() as db, db.begin():
            row = db.get_one(ResearchItem, UUID(item["id"]))
            row.metrics_json = dict(
                source="tts_official" if gmv else "sorftime",
                gmv=gmv,
                sku_orders=orders,
                views=views,
                score=score,
                category="generic",
                author_name=f"user{index}",
                segment_count=index + 1,
                engagement_rate=index / 10,
                published_at=f"2026-01-0{index + 1}",
            )
    rows = get(c, h, base)
    assert [r["creator"] for r in rows] == ["user2", "user1", "user0", "user3"]
    assert rows[0]["recommended_mode"] == "clone" and rows[2]["recommended_mode"] == "mix"
    assert get(c, h, base + "?sort_by=orders")[0]["orders"] == 10
    for key in ("views", "er", "published_at"):
        assert get(c, h, base + "?sort_by=" + key)[0]["source_channel"] == "sorftime"
    assert get(c, h, base + "?category=generic&creator=USER1&source_channel=tts_api") == [rows[1]]


def test_switch(workspace, morning, monkeypatch):
    from app.harness import daily_automation as daily

    c, h, _, _, pid, _ = workspace
    guest = reader(workspace)
    _, process, calls = morning

    def path(s=""):
        return f"automations{s}?project_id={pid}"

    assert len(get(c, guest, path())) == 2
    toggle = path("/collection")
    assert c.put(toggle, headers=guest, json={"enabled": True}).status_code == 403
    assert c.put(toggle, headers=h, json={"enabled": True}).json()["next_run_at"]
    call = path("/track_a_mix/run")
    data = request()
    assert c.post(call, headers=guest, json=data).status_code == 403
    row = post(c, h, call, data, 202)
    assert post(c, h, call, data, 202)["id"] == row["id"]
    assert row["slot_index"] == 2 and len(calls) == 1
    assert c.post(path("/collection/run"), headers=h, json=data).status_code == 409
    monkeypatch.setattr(daily, "_fetch", lambda *_: pytest.fail("A-only fetched"))
    process(calls[0])
    collection, mix = get(c, h, path())
    assert mix["last_run"]["id"] == row["id"] and not collection["last_run"]
    monkeypatch.setattr(daily, "_fetch", lambda *_: ([], None))
    monkeypatch.setattr(daily.daily_mix, "prepare", lambda *_: pytest.fail("unexpected mix"))
    row = post(c, h, path("/collection/run"), request(), 202)
    process(calls[1])
    assert get(c, h, path())[0]["last_run"]["id"] == row["id"]
    assert not c.put(toggle, headers=h, json={"enabled": False}).json()["next_run_at"]


def test_schedule(workspace, selected_b, batch, monkeypatch):
    from app.harness import draftpilot

    c, h, _, _, pid, _ = workspace
    base, cid, vid = selected_b
    device = dict(PHONE, account_handle="@sample", channel_name="示例", platform="demo")
    monkeypatch.setattr(get_settings(), "draftpilot_devices_json", SecretStr(json.dumps([device])))
    calls = []
    monkeypatch.setattr(draftpilot, "enqueue", calls.append)
    slot = get(c, h, base + "/devices")[0]
    assert slot["account_handle"] == "@sample" and "base_url" not in slot
    clip = batch[0]
    post(c, h, url(clip), approval(clip))
    post(c, h, url(clip, "select"), selection(clip))
    aid = clip["output_version_id"]
    title = select_title(c, h, pid, aid, title="A different perspective")
    root = f"assets/scripts?project_id={pid}"
    assert {i["source"] for i in get(c, h, root)["items"]} == {"analysis", "storyboard", "track_a"}
    path = "publish/plans/batch"
    data = request(
        project_id=pid,
        device_key="slot1",
        output_version_ids=[vid, aid],
        candidate_ids=[cid, title],
        scheduled_at=schedule(),
        product_url="https://example.invalid/p",
    )
    assert c.post(path, headers=h, json=dict(data, candidate_ids=[cid, cid])).status_code == 409
    assert not get(c, h, base)["plans"]
    plans = post(c, h, path, data)
    assert post(c, h, path, data) == plans
    assert len(plans) == 2 and plans[0]["scheduled_at"] < plans[1]["scheduled_at"]
    assert all(
        p["account"] == "@sample" and p["device_key"] == "slot1" and p["status"] == "draft"
        for p in plans
    )
    push = request(device_key="slot1", plan_ids=[p["id"] for p in plans])
    post(c, h, base + "/draftpilot/push", push, 409)
    for p in plans:
        confirm(c, h, base, p)
    post(c, h, base + "/draftpilot/push", push, 202)
    assert calls == ["slot1"]


@pytest.mark.skipif(not POSTGRES, reason="isolated PostgreSQL")
def test_upgrade_and_refusal(isolated):
    cfg = Config(INI)
    prior = "0027_daily_track_a_mix"
    head = "0028_v15a_backend_upgrade"
    command.upgrade(cfg, prior)
    uid, pid, _ = seed(isolated)
    command.upgrade(cfg, head)
    assert "research_downloads" in inspect(isolated).get_table_names()
    command.downgrade(cfg, prior)
    assert "product_code" not in {col["name"] for col in inspect(isolated).get_columns("assets")}
    command.upgrade(cfg, head)
    with Session(isolated) as db, db.begin():
        db.add(
            ResearchDownload(
                project_id=pid,
                actor_id=uid,
                source_url="https://example.invalid/test",
                request_id=uuid4(),
            )
        )
    with pytest.raises(DBAPIError, match="refused"):
        command.downgrade(cfg, prior)
    with Session(isolated) as db:
        assert db.scalar(select(ResearchDownload.id))
