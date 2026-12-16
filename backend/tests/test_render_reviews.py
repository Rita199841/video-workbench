"""A real four-shot review chain with local fixture media and no external requests."""

import json
from uuid import UUID, uuid4

import pytest
from test_renders import analysis as analysis
from test_renders import draft as draft
from test_renders import locked as locked
from test_renders import setup_story as setup_story
from test_renders import upload as upload
from test_storyboard import lock_analysis, reconcile

from app.models import AssetVersion


@pytest.fixture
def story(workspace, setup_story, upload):
    """Four one-second shots. At 00:03 the fourth shot starts, not the third."""
    c, owner, *_ = workspace
    original, url, data, queue, generate, execute = setup_story
    lock_analysis(c, owner, original["id"])
    reconcile(c, owner, original["charge_id"], 2)
    red = upload("red", scope="licensed_editable", url=None)["version_id"]
    data["asset_version_ids"].append(red)
    data["brief"]["duration_sec"] = 4
    plan, _ = generate.return_value
    shot = plan["shots"][0]
    plan["shots"] = [
        {**shot, "subtitle": "准备出发"},
        {**shot, "subtitle": "打开背包", "asset_version_id": red},
        {**shot, "subtitle": "放入台灯"},
        {**shot, "subtitle": "Take it along"},
    ]
    return url, data, queue, generate, execute


def post(c, user, path, data, status=200):
    response = c.post(path, headers=user, json=data)
    assert response.status_code == status, response.text
    return response.json()


def event(run, action="comment", **details):
    body = {
        "request_key": str(uuid4()),
        "output_version_id": run["output_version_id"],
        "action": action,
        "message": "请缩短末镜字幕" if action == "comment" else "已逐镜核对",
    }
    if action == "comment":
        body.update(at_ms=3000, severity="change")
    return {**body, **details}


@pytest.fixture
def first(workspace, locked):
    c, owner, *_ = workspace
    path, data, _, renderer, execute = locked
    original = renderer.side_effect

    def render(directory, shots, clips):
        video, svml = original(directory, shots, clips)
        # Make overwrites observable when comparing downloads across two versions.
        for output in (video, svml, directory / "project.zip"):
            output.write_bytes(output.read_bytes() + shots[-1]["subtitle"].encode())
        receipt = directory / "delivery.json"
        checks = json.loads(receipt.read_text())
        checks["frame_count"] = 120
        receipt.write_text(json.dumps(checks))
        return video, svml

    renderer.side_effect = render
    run = post(c, owner, path, data, 202)
    assert run["review_status"] is None
    result = execute(run["id"])
    assert result["review_status"] == result["status"] == "waiting_review"
    assert result["delivery_version"] == 1 and not result["parent_render_id"]
    assert result["root_delivery_task_id"] == result["id"]
    return result


@pytest.fixture
def returned(workspace, first):
    c, owner, *_ = workspace
    path = f"renders/{first['id']}/review"
    page = post(c, owner, path, event(first))
    comment = page["events"][0]
    body = {
        "request_key": str(uuid4()),
        "comment_id": comment["id"],
        "output_version_id": first["output_version_id"],
        "asset_version_id": page["shots"][-1]["asset_version_id"],
        "subtitle": "带走吧",
        "confirmed": True,
    }
    revisions = f"renders/{first['id']}/revisions"
    post(c, owner, revisions, body, 409)
    result = post(c, owner, path, event(first, "changes_requested"))
    assert result["render"]["review_status"] == "changes_requested"
    return revisions, body


def test_shared_review_endpoint_binds_version_and_reuses_decision(workspace, first):
    c, owner, guest, *_ = workspace
    path = f"reviews?rid={first['id']}"
    data = event(first, "approved")
    post(c, guest, path, data, 404)
    post(c, owner, path, {**data, "output_version_id": str(uuid4())}, 409)
    decision = post(c, owner, path, data)
    assert decision["render"]["selected_output_version_id"] == first["output_version_id"]
    assert post(c, owner, f"renders/{first['id']}/review", data) == decision
    assert len(decision["events"]) == 1


def test_review_positions_are_version_bound_and_idempotent(workspace, first):
    c, owner, guest, name, pid, _ = workspace
    path = f"renders/{first['id']}/review"
    assert c.get(path).status_code == 401
    assert c.get(path, headers=guest).status_code == 404
    post(c, guest, path, event(first), 404)
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "member"})
    post(c, guest, path, event(first, "approved"), 403)
    post(c, owner, path, event(first, "changes_requested"), 409)
    post(c, owner, path, event(first, output_version_id=str(uuid4())), 409)
    for time in (-1, True, 4000, 3000.1):
        post(c, guest, path, event(first, at_ms=time), 422)
    post(c, guest, path, event(first, message="  "), 422)
    for i, (position, number) in enumerate([(0, 1), (2999, 3), (3000, 4), (3999, 4)], 1):
        data = event(first, at_ms=position, severity="note")
        for _ in range(2):
            rows = post(c, guest, path, data)["events"]
            assert len(rows) == i
            row = next(item for item in rows if item["request_key"] == data["request_key"])
            assert (row["at_ms"], row["shot_number"]) == (position, number)
            assert row["output_version_id"] == first["output_version_id"]
        post(c, guest, path, {**data, "message": "另一个请求"}, 409)
    assert c.delete(f"{members}/{name}", headers=owner).status_code == 204
    assert c.get(path, headers=guest).status_code == 404


@pytest.mark.parametrize("severity", ["blocker", "change"])
def test_exception_requires_admin_and_reason(workspace, first, severity):
    c, owner, guest, name, pid, _ = workspace
    path = f"renders/{first['id']}/review"
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"})
    initial = post(c, guest, path, event(first, severity=severity))
    decision = event(first, "approved")
    post(c, owner, path, decision, 409)
    decision["exception_reason"] = "复检已确认字幕未遮挡商品"
    post(c, guest, path, decision, 403)
    post(c, owner, path, decision, 409)
    decision["exception_comment_ids"] = [initial["events"][0]["id"]]
    fresh = post(c, guest, path, event(first, severity="blocker", at_ms=1))
    post(c, owner, path, decision, 409)
    decision["exception_comment_ids"] = [e["id"] for e in fresh["events"]]
    for _ in range(2):
        page = post(c, owner, path, decision)
        assert len(page["events"]) == 3
        assert page["render"]["review_status"] == "approved"
        assert page["render"]["selected_output_version_id"] == first["output_version_id"]
        assert any(e["exception_reason"] == decision["exception_reason"] for e in page["events"])
    post(c, owner, path, event(first, "changes_requested"), 409)
    post(c, guest, path, event(first), 409)


def test_only_confirmed_authorized_one_shot_repair(workspace, first, returned, locked, analysis):
    c, owner, guest, name, pid, _ = workspace
    path, repair = returned
    post(c, guest, path, repair, 404)
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    post(c, guest, path, repair, 403)
    post(c, owner, path, {**repair, "output_version_id": str(uuid4())}, 409)
    for change in [
        {"confirmed": False},
        {"confirmed": 1},
        {"subtitle": "Take it along"},
        {"subtitle": "Take   it\nalong"},  # Same words after caption layout.
        {"subtitle": "治近视"},
        {"subtitle": "Three levels of light"},  # Verbatim reference caption.
        {"asset_version_id": analysis[1]["asset_version_id"]},
        {"asset_version_id": str(uuid4())},
        {"shot_number": 2},
    ]:
        post(c, owner, path, {**repair, **change}, 422)
    assert locked[2] == [UUID(first["id"])]


def test_repair_keeps_original_and_requires_new_review(workspace, first, returned, locked, draft):
    c, owner, guest, name, pid, _ = workspace
    path, repair = returned
    _, _, queue, renderer, execute = locked
    source = f"renders/{first['id']}"
    original = c.get(source + "/review", headers=owner).json()
    versions = draft[0] + "/versions"
    assert c.get(versions, headers=owner).json() == [draft[1]]

    def files(route):
        blobs = []
        for kind in ("video", "svml", "project"):
            result = c.get(f"{route}/{kind}", headers=owner)
            assert result.status_code == 200
            blobs.append(result.content)
        return blobs

    def costs():
        return [
            c.get(f"projects/{pid}/cost-{k}", headers=owner).json() for k in ("budget", "entries")
        ]

    old_files = files(source)
    before = costs()
    c.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"})
    red = original["shots"][1]["asset_version_id"]
    assert red != repair["asset_version_id"]
    repair["asset_version_id"] = red
    child = post(c, guest, path, repair, 202)
    assert child["delivery_version"] == 2
    assert child["parent_render_id"] == child["root_delivery_task_id"] == first["id"]
    assert child["review_status"] is None
    assert post(c, guest, path, repair, 202) == child
    post(c, guest, path, {**repair, "subtitle": "不同内容"}, 409)
    post(c, guest, path, {**repair, "request_key": str(uuid4())}, 409)
    assert queue == [UUID(first["id"]), UUID(child["id"])]
    target = f"renders/{child['id']}"
    assert c.get(target + "/review", headers=owner).status_code == 409
    second = execute(child["id"])
    assert second["review_status"] == second["status"] == "waiting_review"
    assert second["selected_output_version_id"] is None
    assert second["output_version_id"] != first["output_version_id"]
    assert execute(child["id"]) == second and renderer.call_count == 2
    post(c, guest, path, {**repair, "request_key": str(uuid4())}, 409)
    assert c.get(versions, headers=owner).json() == [draft[1]]
    actual = renderer.call_args.args[1]
    assert actual[:-1] == draft[1]["shots"][:-1]
    assert actual[-1] == {**draft[1]["shots"][-1], "subtitle": "带走吧", "asset_version_id": red}
    assert files(source) == old_files
    assert all(a != b for a, b in zip(files(target), old_files, strict=True))
    current = c.get(target + "/review", headers=guest).json()
    assert current["events"] == []
    assert current["shots"][:-1] == original["shots"][:-1]
    post(c, guest, target + "/review", event(first), 409)
    choice = post(c, guest, target + "/review", event(second, "approved"))
    assert choice["render"]["review_status"] == "approved"
    assert choice["render"]["selected_output_version_id"] == second["output_version_id"]
    old = c.get(source + "/review", headers=owner).json()
    assert old["render"]["selected_output_version_id"] == second["output_version_id"]
    assert old["child_render_id"] == second["id"]
    assert old["events"] == original["events"] and old["shots"] == original["shots"]
    assert old["render"]["review_status"] == "changes_requested"
    assert costs() == before


def test_comment_cannot_cross_delivery_chains(workspace, first, returned, locked):
    c, owner, *_ = workspace
    _, repair = returned
    url, data, _, _, execute = locked
    another = post(c, owner, url, {**data, "request_key": str(uuid4())}, 202)
    row = execute(another["id"])
    assert row["root_delivery_task_id"] != first["id"]
    path = f"renders/{row['id']}"
    post(c, owner, path + "/review", event(row))
    post(c, owner, path + "/review", event(row, "changes_requested"))
    other = {**repair, "output_version_id": row["output_version_id"]}
    post(c, owner, path + "/revisions", other, 422)


def test_corrupt_video_cannot_be_approved(workspace, first, tmp_path):
    c, owner, _, _, pid, _ = workspace
    path = f"renders/{first['id']}/review"
    folder = tmp_path / "files" / "projects" / pid / "deliveries" / first["output_version_id"]
    video = folder / "final.mp4"
    video.write_bytes(b"x" * video.stat().st_size)
    post(c, owner, path, event(first, "approved"), 409)
    sheet = c.get(path, headers=owner).json()
    assert sheet["events"] == [] and sheet["render"]["selected_output_version_id"] is None


@pytest.mark.parametrize("corrupt", ["svml", "clip"])
def test_repair_rechecks_fingerprints_and_only_retries_explicitly(
    workspace, first, returned, locked, tmp_path, corrupt
):
    c, owner, _, _, pid, session = workspace
    path, repair = returned
    _, _, queue, renderer, execute = locked
    run = post(c, owner, path, repair, 202)
    files = tmp_path / "files"
    if corrupt == "svml":
        file = files / "projects" / pid / "deliveries" / first["output_version_id"] / "main.svml"
    else:
        with session() as db:
            file = files / db.get_one(AssetVersion, UUID(repair["asset_version_id"])).storage_key
    saved = file.read_bytes()
    file.write_bytes(b"x" * len(saved))
    failed = execute(run["id"])
    assert failed["status"] == "failed" and failed["output_version_id"] is None
    file.write_bytes(saved)
    assert post(c, owner, path, repair, 202) == failed
    assert execute(run["id"]) == failed
    assert len(queue) == 2 and renderer.call_count == 1
    retry = post(c, owner, path, {**repair, "request_key": str(uuid4())}, 202)
    assert retry["id"] != run["id"] and retry["delivery_version"] == 2
    assert execute(retry["id"])["review_status"] == "waiting_review"
    assert len(queue) == 3 and renderer.call_count == 2


def test_revising_one_comment_does_not_bypass_another_blocker(workspace, first, locked):
    c, owner, *_ = workspace
    path = f"renders/{first['id']}"
    comment = post(c, owner, path + "/review", event(first))["events"][0]
    before = post(
        c, owner, path + "/review", event(first, at_ms=100, severity="blocker", message="核对首镜")
    )
    post(c, owner, path + "/review", event(first, "changes_requested"))
    child = post(
        c,
        owner,
        path + "/revisions",
        {
            "request_key": str(uuid4()),
            "output_version_id": first["output_version_id"],
            "comment_id": comment["id"],
            "asset_version_id": before["shots"][-1]["asset_version_id"],
            "subtitle": "带走吧",
            "confirmed": True,
        },
        202,
    )
    second = locked[-1](child["id"])
    endpoint = f"renders/{child['id']}/review"
    (note,) = c.get(endpoint, headers=owner).json()["events"]
    assert note["shot_number"] == 1 and note["severity"] == "blocker"
    assert note["carried_from_id"] == before["events"][1]["id"]
    assert note["output_version_id"] == second["output_version_id"]
    post(c, owner, endpoint, event(second, "approved"), 409)


def test_different_asset_id_with_identical_bytes_does_not_clear_issue(workspace, first, returned):
    c, owner, _, _, _, session = workspace
    path, repair = returned
    review = c.get(f"renders/{first['id']}/review", headers=owner).json()
    other = review["shots"][1]["asset_version_id"]
    assert other != repair["asset_version_id"]
    with session() as db:
        source = db.get_one(AssetVersion, UUID(repair["asset_version_id"]))
        db.get_one(AssetVersion, UUID(other)).sha256 = source.sha256
        db.commit()
    data = {**repair, "asset_version_id": other, "subtitle": review["shots"][-1]["subtitle"]}
    post(c, owner, path, data, 422)
