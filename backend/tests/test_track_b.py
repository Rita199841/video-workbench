"""Use approved story fixtures and real media checks; no external providers."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from test_renders import draft as draft
from test_renders import locked as locked
from test_research import URL
from test_research import upload as upload
from test_storyboard import setup_story as setup_story
from test_storyboard import story as story
from test_video_analysis import analysis as analysis

from app.harness.track_b import ObjectSlot, TrackBSubmission, _gate
from app.models import AssetVersion, CostEntry, RenderRun


@pytest.fixture
def plan(workspace, locked):
    c, owner, _, _, pid, _ = workspace
    root = f"projects/{pid}/viral-clone/track-b"
    (row,) = c.get(root + "/scripts", headers=owner).json()
    version = row["latest"]
    return root, {
        "projectId": pid,
        "scriptVersionId": version["id"],
        "idempotencyKey": str(uuid4()),
        "referenceVersionId": row["reference_version_id"],
        "referenceUrl": URL,
        "skipPilot": False,
        "decision": "standard",
        "slots": [
            dict(
                id="S01",
                startSec=0,
                endSec=1,
                risk="medium",
                mode="real_clip",
                clipVersionId=version["shots"][0]["asset_version_id"],
            )
        ],
    }


def test_validation_checks_only(workspace, plan, tmp_path):
    c, owner, guest, name, pid, session = workspace
    root, data = plan
    url = root + "/validate"
    assert c.get(root + "/scripts", headers=guest).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    assert len(c.get(root + "/scripts", headers=guest).json()) == 1
    assert c.post(url, headers=guest, json=data).status_code == 403
    assert (
        c.get(
            root + "/scripts", headers=owner, params={"reference_version_id": str(uuid4())}
        ).json()
        == []
    )
    with session() as db:
        costs = db.scalar(select(func.count()).select_from(CostEntry))
    for _ in range(2):
        reply = c.post(url, headers=owner, json=data)
        assert reply.status_code == 200, reply.text
        assert reply.json()["status"] == "validated_only"
        assert reply.json()["swapCount"] == 0
    with session() as db:
        assert db.scalar(select(func.count()).select_from(CostEntry)) == costs
        assert not db.scalar(select(RenderRun))
        src = db.get(AssetVersion, UUID(data["referenceVersionId"]))
        (tmp_path / "files" / src.storage_key).write_bytes(b"changed")
    assert c.post(url, headers=owner, json=data).status_code == 422


def test_slot_boundaries_and_source(workspace, plan):
    c, owner, *_ = workspace
    root, data = plan

    def check(status, **changes):
        r = c.post(root + "/validate", headers=owner, json=data | changes)
        assert r.status_code == status, r.text

    slot = data["slots"][0]
    for part in (
        {"id": "S02"},
        {"endSec": 0.9},
        {"clipVersionId": data["referenceVersionId"]},
        {"clipVersionId": str(uuid4())},
        {"fake": True},
    ):
        check(422, slots=[slot | part])
    check(404, scriptVersionId=str(uuid4()))
    check(422, projectId=str(uuid4()))
    check(422, referenceUrl="https://example.org/another")
    check(422, referenceVersionId=str(uuid4()))
    clip = slot.pop("clipVersionId")
    slot.update(
        mode="swap_object",
        swapSourceVersionId=clip,
        visualLockVersionId=clip,
        fallbackClipVersionId=clip,
        provider="wan_vace_local",
    )
    check(200)
    check(422, skipPilot=True)
    slot.update(risk="high")
    check(422)
    check(200, decision="force")
    check(200, decision="fallback")
    for key in ["swapSourceVersionId", "visualLockVersionId", "fallbackClipVersionId"]:
        check(422, decision="fallback", slots=[slot | {key: data["referenceVersionId"]}])
    slot.update(provider="wan_animate_local")
    check(422, decision="force")


def test_priority_and_fallback(plan):
    _, raw = plan
    data = TrackBSubmission.model_validate(raw)
    slots = [
        ObjectSlot(
            id=f"S{i}",
            startSec=i,
            endSec=i + 1,
            risk=risk,
            mode="swap_object",
            swapSourceVersionId=uuid4(),
            visualLockVersionId=uuid4(),
            fallbackClipVersionId=uuid4(),
        )
        for i, risk in enumerate(["low", "medium", "high", "high"])
    ]
    data.decision = "force"
    assert _gate(data, slots) == (4, "S2")
    data.skip_pilot = True
    assert _gate(data, slots) == (4, None)
    data.decision = "fallback"
    assert _gate(data, slots) == (2, "S1")


def test_timeline_resolves_only_finished_project_delivery(workspace, locked):
    c, owner, guest, name, pid, _ = workspace
    url, data, _, _, execute = locked
    path = f"projects/{pid}/viral-clone/track-b/timeline"
    rid = c.post(url, headers=owner, json=data).json()["id"]
    assert c.get(path, headers=owner).status_code == 404
    execute(rid)
    specific = f"{path}?render_id={rid}"
    assert c.get(specific, headers=guest).status_code == 404
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    r = c.get(specific, headers=guest)
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
    assert r.json() == c.get(path, headers=owner).json()
    assert r.json()["render_id"] == rid
    assert r.json()["story"]["latest"]["id"] == data["script_version_id"]
    assert c.get(f"{path}?render_id={uuid4()}", headers=owner).status_code == 404
    other = c.post("projects", headers=owner, json={"name": "其他项目", "product": "样品"}).json()
    assert c.get(specific.replace(pid, other["id"]), headers=owner).status_code == 404
