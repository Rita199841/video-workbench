"""Local attribution and routing with generated one-second MP4s and real project access."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from test_research import upload as upload

from app.models import (
    AnalysisRun,
    AssetVersion,
    AuditEvent,
    CostEntry,
    RenderRun,
    Reservation,
    StoryboardRun,
)


def stock(version, category="SCN"):
    return {"asset_version_id": version, "category_code": category}


def setup_track(workspace, upload):
    c, owner, _, _, pid, _ = workspace
    ref = upload()
    item = c.get(f"projects/{pid}/research-items", headers=owner).json()[0]
    segment = {
        "start_ms": 0,
        "text": "Where should it go?",
        "role": "钩子",
        "category_code": "SCN",
        "visual": "桌面",
        "technique": "提问",
        "evidence": "台词",
        "why_effective": "可能引起好奇",
    }
    data = {
        "request_key": str(uuid4()),
        "asset_version_id": ref["version_id"],
        "previous_run_id": None,
        "segments": [segment],
        "inventory": [],
    }
    return f"research-items/{item['id']}/track-a", data


@pytest.fixture
def track(workspace, upload):
    *_, pid, session = workspace
    yield setup_track(workspace, upload)

    # Selecting either route must not dispatch production, reserve budget or create charges.
    with session() as db:
        for table in (AnalysisRun, StoryboardRun, RenderRun, Reservation, CostEntry):
            assert db.scalar(select(table.id).where(table.project_id == UUID(pid))) is None


def test_preflight_uses_actual_durations_and_preserves_route(workspace, upload, track):
    c, owner, _, _, _, session = workspace
    path, data = track
    a = upload("red", scope="internal_original", url=None)
    b = upload("blue", scope="licensed_editable", url=None)
    data["inventory"] = [stock(a["version_id"]), stock(b["version_id"], "SET")]
    data["segments"].append(
        {
            **data["segments"][0],
            "role": "使用",
            "category_code": "SET",
            "start_ms": 400,
            "text": "Right here.",
            "visual": "放下灯",
        }
    )
    assert c.get(path, headers=owner).json() is None
    response = c.post(path, headers=owner, json=data)
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["code"] == 0 and run["route"] is None
    assert run["asset_version_id"] == data["asset_version_id"]
    assert run["inventory"] == data["inventory"]
    first, last = run["segments"]
    assert [first["end_ms"], last["end_ms"]] == [400, 1000]
    assert [first["need_ms"], last["need_ms"]] == [300, 450]
    assert all(s["mix_ok"] and s["candidates"] == 1 for s in (first, last))
    assert c.post(path, headers=owner, json=data).json() == run
    changed = {**data, "inventory": []}
    assert c.post(path, headers=owner, json=changed).status_code == 409
    route = f"{path}/{run['id']}/route"
    chosen = c.post(route, headers=owner, json={"route": "A"}).json()
    assert chosen["route"] == "A" and chosen["id"] == run["id"]
    assert c.post(route, headers=owner, json={"route": "A"}).json() == chosen
    assert c.post(route, headers=owner, json={"route": "B"}).status_code == 409
    assert c.get(path, headers=owner).json() == chosen
    with session() as db:
        events = db.scalars(select(AuditEvent.action).filter_by(target_id=UUID(run["id"])))
        assert sorted(events) == ["track_a.checked", "track_a.routed"]


def test_changed_clip_invalidates_preflight_before_routing(workspace, upload, track):
    c, owner, _, _, _, session = workspace
    path, data = track
    clip = upload("red", scope="internal_original", url=None)
    data["inventory"] = [stock(clip["version_id"])]
    run = c.post(path, headers=owner, json=data).json()
    assert run["code"] == 0
    # Simulate a corrected duration in the registry between preview and handoff.
    with session() as db, db.begin():
        db.get(AssetVersion, UUID(clip["version_id"])).duration_ms = 749
    route = f"{path}/{run['id']}/route"
    assert c.post(route, headers=owner, json={"route": "A"}).status_code == 409
    assert c.get(path, headers=owner).json() == run
    retry = {**data, "request_key": str(uuid4()), "previous_run_id": run["id"]}
    updated = c.post(path, headers=owner, json=retry).json()
    assert updated["code"] == 3 and updated["version"] == 2
    assert updated["segments"][0]["longest_ms"] == 749


def test_missing_stock_retains_evidence_and_allows_only_b(workspace, track):
    c, owner, *_ = workspace
    path, data = track
    run = c.post(path, headers=owner, json=data).json()
    assert run["code"] == 3
    (segment,) = run["segments"]
    assert segment["why_effective"] == data["segments"][0]["why_effective"]
    assert not segment["mix_ok"] and segment["reason"] and segment["need_ms"] == 750
    route = f"{path}/{run['id']}/route"
    assert c.post(route, headers=owner, json={"route": "A"}).status_code == 409
    assert c.get(path, headers=owner).json() == run
    chosen = c.post(route, headers=owner, json={"route": "B"}).json()
    assert chosen["route"] == "B" and chosen["segments"] == run["segments"]
    assert c.get(path, headers=owner).json() == chosen


def test_recheck_invalidates_previous_decision_target(workspace, track, upload):
    c, owner, *_ = workspace
    path, data = track
    first = c.post(path, headers=owner, json=data).json()
    clip = upload("blue", scope="internal_original", url=None)
    retry = {**data, "request_key": str(uuid4()), "inventory": [stock(clip["version_id"])]}
    assert c.post(path, headers=owner, json=retry).status_code == 409
    retry["previous_run_id"] = first["id"]
    latest = c.post(path, headers=owner, json=retry).json()
    assert latest["id"] != first["id"] and latest["code"] == 0
    stale = f"{path}/{first['id']}/route"
    assert c.post(stale, headers=owner, json={"route": "B"}).status_code == 409
    assert c.get(path, headers=owner).json() == latest


def test_invalid_evidence_and_source_never_create_run(workspace, track):
    c, owner, _, _, pid, _ = workspace
    path, data = track
    link = c.post(
        f"projects/{pid}/research-items",
        headers=owner,
        json={"source_url": "https://example.org/no-mp4"},
    ).json()
    unbound = f"research-items/{link['id']}/track-a"
    assert c.post(unbound, headers=owner, json=data).status_code == 409
    wrong = {**data, "asset_version_id": str(uuid4())}
    assert c.post(path, headers=owner, json=wrong).status_code == 409
    s = data["segments"][0]
    for bad in (
        [],
        [s, s],
        [{**s, "start_ms": 1}],
        [s, {**s, "start_ms": 1000}],
        [{**s, "text": " "}],
        [{**s, "category_code": "../SCN"}],
        [{**s, "evidence": "猜测"}],
    ):
        assert c.post(path, headers=owner, json={**data, "segments": bad}).status_code == 422
    assert c.get(path, headers=owner).json() is None


def test_membership_is_checked_for_read_preflight_and_routing(workspace, track):
    c, owner, guest, name, pid, _ = workspace
    path, data = track
    run = c.post(path, headers=owner, json=data).json()
    route = f"{path}/{run['id']}/route"
    assert c.get(path).status_code == 401
    assert c.get(path, headers=guest).status_code == 404
    assert c.post(path, headers=guest, json=data).status_code == 404
    assert c.post(route, headers=guest, json={"route": "B"}).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert c.get(path, headers=guest).json() == run
    assert c.post(path, headers=guest, json=data).status_code == 403
    assert c.post(route, headers=guest, json={"route": "B"}).status_code == 403
    assert c.get(path, headers=owner).json() == run


def test_inventory_excludes_other_projects_references_and_copies(
    workspace, track, upload, tmp_path
):
    c, owner, _, _, pid, _ = workspace
    path, data = track
    other = c.post("projects", headers=owner, json={"name": "other", "product": "cup"}).json()
    ref = upload("red")
    blue = upload("blue", scope="internal_original", url=None)

    def copy_clip(project, color):
        content = (tmp_path / f"{color}.mp4").read_bytes()
        body = {
            "project_id": project,
            "scope": "internal_original",
            "name": "copy.mp4",
            "size_bytes": len(content),
        }
        ticket = c.post("uploads", headers=owner, json=body).json()["id"]
        headers = {**owner, "Content-Type": "video/mp4"}
        c.put(f"uploads/{ticket}/content", headers=headers, content=content).raise_for_status()
        return c.post(f"uploads/{ticket}/complete", headers=owner).json()["version_id"]

    for invalid in (
        [stock(ref["version_id"])],
        [stock(copy_clip(pid, "green"))],
        [stock(copy_clip(other["id"], "blue"))],
        [stock(blue["version_id"])] * 2,
        [{**stock(blue["version_id"]), "duration_ms": 60000}],
    ):
        assert c.post(path, headers=owner, json={**data, "inventory": invalid}).status_code == 422
    assert c.get(path, headers=owner).json() is None


def test_b_handoff_ignores_later_a_stock_change(workspace, upload, track):
    c, owner, _, _, _, session = workspace
    path, data = track
    clip = upload("red", scope="internal_original", url=None)
    data["inventory"] = [stock(clip["version_id"])]
    run = c.post(path, headers=owner, json=data).json()
    routed = c.post(f"{path}/{run['id']}/route", headers=owner, json={"route": "B"})
    assert routed.status_code == 200
    with session() as db, db.begin():
        db.get_one(AssetVersion, UUID(clip["version_id"])).duration_ms = 749
    restored = c.get(path + "/handoff", headers=owner)
    assert restored.status_code == 200 and restored.json() == routed.json()
