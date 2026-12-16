"""Review real two-shot Track A previews. No review request may dispatch a paid job."""

from uuid import UUID, uuid4

import pytest
from test_track_a_mix import plan as plan
from test_track_a_mix import routed as routed
from test_track_a_mix import track as track
from test_track_a_mix import upload as upload

CHECKS = dict.fromkeys(
    ("opening", "product", "semantics", "text", "continuity", "audio", "overall"), True
)


def url(mix, action="review"):
    return f"track-a/mixes/{mix['id']}/{action}"


def post(c, user, path, data, expected=200):
    result = c.post(path, headers=user, json=data)
    assert result.status_code == expected, result.text
    return result.json()


def request_for(mix, **fields):
    return {
        "request_key": str(uuid4()),
        "output_version_id": mix["output_version_id"],
        **fields,
    }


def comment(mix, start=400, end=1000, severity="change"):
    return request_for(
        mix, action="comment", at_ms=start, end_ms=end, severity=severity, message="调整入点"
    )


def approval(mix, *reviewed):
    return request_for(
        mix,
        action="approved",
        message="已看完整片并核对静音方案",
        checks=CHECKS,
        reviewed_comment_ids=list(reviewed),
    )


def send_back(mix):
    return request_for(mix, action="changes_requested", message="按批注调整局部镜头")


def selection(mix, previous=None):
    return request_for(mix, confirmed=True, previous_selected_output_version_id=previous)


@pytest.fixture
def first(workspace, routed):
    c, owner, *_ = workspace
    path, body, _, execute = routed
    job = post(c, owner, path, body, 202)
    assert c.get(url(job), headers=owner).status_code == 409
    mix = execute(job["id"])
    assert mix["actual_frames"] == [12, 18] and mix["review_decision"] is None
    return mix


def test_member_comments_use_half_open_shot_boundaries(workspace, first):
    c, owner, guest, name, pid, _ = workspace
    path = url(first)
    assert c.get(path).status_code == 401
    assert c.get(path, headers=guest).status_code == 404
    post(c, guest, path, comment(first), 404)
    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "member"}).raise_for_status()
    response = c.get(path, headers=guest)
    assert response.json()["technical_ok"] and "no-store" in response.headers["cache-control"]
    post(c, guest, path, approval(first), 403)
    post(c, owner, path, {**comment(first), "output_version_id": str(uuid4())}, 409)

    for start, end in [(-1, 10), (False, 1), (399, 401), (400, 400), (405, 401), (999, 1001)]:
        post(c, guest, path, comment(first, start, end), 422)
    post(c, guest, path, {**comment(first), "message": "   "}, 422)
    post(c, guest, path, {**comment(first), "shot_number": 1}, 422)

    for number, (start, end) in enumerate(((0, 400), (400, 1000)), 1):
        data = comment(first, start, end, "note")
        for _ in range(2):
            events = post(c, guest, path, data)["events"]
            assert len(events) == number
            event = next(e for e in events if e["request_key"] == data["request_key"])
            assert (event["shot_number"], event["at_ms"], event["end_ms"]) == (number, start, end)
            assert event["output_version_id"] == first["output_version_id"]
        post(c, owner, path, data, 409)
        post(c, guest, path, {**data, "message": "意见变更"}, 409)
    post(c, owner, path, send_back(first), 409)  # Notes alone do not require changes.
    post(c, guest, path, comment(first))
    post(c, guest, path, send_back(first), 403)
    c.delete(f"{members}/{name}", headers=owner).raise_for_status()
    assert c.get(path, headers=guest).status_code == 404


def test_every_check_and_exact_admin_exception_are_required(workspace, first):
    c, owner, editor, name, pid, _ = workspace
    path = url(first)
    c.put(
        f"projects/{pid}/members", headers=owner, json={"username": name, "role": "editor"}
    ).raise_for_status()
    decision = approval(first)
    for field in CHECKS:
        incomplete = {k: v for k, v in CHECKS.items() if k != field}
        post(c, owner, path, {**decision, "checks": incomplete}, 422)
    for pending in (False, 1, "true", None):
        post(c, owner, path, {**decision, "checks": {**CHECKS, "opening": pending}}, 422)

    initial = post(c, editor, path, comment(first, 0, 200, "blocker"))
    post(c, owner, path, decision, 409)
    decision.update(
        exception_reason="已确认展示的是正确示例",
        exception_comment_ids=[initial["events"][0]["id"]],
    )
    post(c, editor, path, decision, 403)
    updated = post(c, editor, path, comment(first))
    post(c, owner, path, decision, 409)
    decision["exception_comment_ids"] = [e["id"] for e in updated["events"]]
    for _ in range(2):
        sheet = post(c, owner, path, decision)
        assert sheet["mix"]["review_decision"] == "approved"
        assert sheet["selected_output_version_id"] is None
        assert len(sheet["events"]) == 3
        event = next(e for e in sheet["events"] if e["action"] == "approved")
        assert (
            event["checks"] == CHECKS and event["exception_reason"] == decision["exception_reason"]
        )
    post(c, editor, path, comment(first), 409)
    post(c, owner, path, send_back(first), 409)


@pytest.fixture
def returned(workspace, routed, first):
    c, owner, *_ = workspace
    _, body, _, _ = routed
    path = url(first)
    post(c, owner, path, comment(first, 0, 20, "note"))
    sheet = post(c, owner, path, comment(first))
    issue = next(e for e in sheet["events"] if e["severity"] == "change")
    repair = request_for(
        first,
        previous_mix_id=first["id"],
        confirmed=True,
        shots=[{**body["shots"][1], "start_ms": 200}],
        audio_version_id=None,
        audio_rights=None,
    )
    post(c, owner, url(first, "revisions"), repair, 409)
    decision = send_back(first)
    for _ in range(2):
        result = post(c, owner, path, decision)
        assert len(result["events"]) == 3
        assert result["mix"]["review_decision"] == "changes_requested"
    post(c, owner, url(first, "select"), selection(first), 409)
    return repair, issue["id"]


def test_revision_only_touches_flagged_shots_and_requires_recheck(
    workspace, routed, first, returned
):
    c, owner, guest, name, pid, _ = workspace
    _, original, queue, execute = routed
    repair, issue_id = returned
    path = url(first, "revisions")
    member = {"username": name, "role": "member"}
    c.put(f"projects/{pid}/members", headers=owner, json=member).raise_for_status()
    post(c, guest, path, repair, 403)
    post(c, owner, path, {**repair, "previous_mix_id": None}, 409)
    post(c, owner, path, {**repair, "output_version_id": str(uuid4())}, 409)
    pick = repair["shots"][0]
    for patch in (
        {"confirmed": False},
        {"shots": [original["shots"][1]]},
        {"shots": [pick, pick]},
        {"shots": [original["shots"][0], pick]},
        {"shots": [{**pick, "start_ms": 551}]},
        {"shots": [{**pick, "asset_version_id": original["shots"][0]["asset_version_id"]}]},
    ):
        post(c, owner, path, {**repair, **patch}, 422)
    queued = post(c, owner, path, repair, 202)
    assert post(c, owner, path, repair, 202)["id"] == queued["id"]
    assert queue == [UUID(first["id"]), UUID(queued["id"])]
    again = {**repair, "request_key": str(uuid4()), "previous_mix_id": queued["id"]}
    post(c, owner, path, again, 409)
    child = execute(queued["id"])
    assert child["parent_mix_id"] == first["id"] and child["version"] == 2
    assert child["output_version_id"] != first["output_version_id"]
    assert child["review_decision"] is None and child["actual_frames"] == [12, 18]
    assert child["shots"][0] == first["shots"][0]
    assert child["shots"][1] == {**first["shots"][1], "start_ms": 200}
    post(c, owner, path, again, 409)

    parent = c.get(url(first), headers=owner).json()
    assert parent["child_mix_id"] == child["id"]
    assert parent["mix"]["shots"] == first["shots"]
    review = c.get(url(child), headers=owner).json()
    assert review["parent_version"] == 1 and not review["events"]
    assert issue_id in {e["id"] for e in review["parent_events"]}
    post(c, owner, url(child), approval(child), 409)
    post(c, owner, url(child), approval(child, str(uuid4())), 409)
    checked = post(c, owner, url(child), approval(child, issue_id))
    assert checked["mix"]["review_decision"] == "approved"
    assert checked["selected_output_version_id"] is None


def test_failed_revision_can_be_retried_as_a_new_attempt(workspace, routed, first, returned):
    c, owner, *_ = workspace
    _, _, queue, execute = routed
    repair, _ = returned
    path = url(first, "revisions")
    # The synthetic clip is long enough but has no audio track.
    voiced = {
        **repair,
        "audio_version_id": repair["shots"][0]["asset_version_id"],
        "audio_rights": "Synthetic fixture",
    }
    job = post(c, owner, path, voiced, 202)
    failed = execute(job["id"])
    assert failed["status"] == "failed" and not failed["output_version_id"]
    retry = {**repair, "request_key": str(uuid4()), "previous_mix_id": job["id"]}
    revised = post(c, owner, path, retry, 202)
    assert revised["version"] == 3 and len(queue) == 3
    assert execute(revised["id"])["status"] == "waiting_review"


def test_selection_is_explicit_versioned_and_frozen_on_recheck(workspace, routed, first, track):
    c, owner, guest, name, pid, _ = workspace
    path, original, _, execute = routed
    chosen = selection(first)
    post(c, owner, url(first, "select"), chosen, 409)
    post(c, owner, url(first), approval(first))
    assert c.get(path, headers=owner).json()["selected_version"] is None
    c.put(
        f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"}
    ).raise_for_status()
    post(c, guest, url(first, "select"), chosen, 403)
    post(c, owner, url(first, "select"), {**chosen, "confirmed": False}, 422)
    for _ in range(2):
        sheet = post(c, owner, url(first, "select"), chosen)
        assert sheet["selected_version"] == 1
        assert sheet["selected_output_version_id"] == first["output_version_id"]

    body = {**original, "request_key": str(uuid4()), "previous_mix_id": first["id"]}
    second = execute(post(c, owner, path, body, 202)["id"])
    assert second["review_decision"] is None
    assert c.get(path, headers=owner).json()["selected_version"] == 1
    post(c, owner, url(second), approval(second))
    switch = url(second, "select")
    post(c, owner, switch, selection(second), 409)
    selected = post(c, owner, switch, selection(second, first["output_version_id"]))
    assert selected["selected_version"] == 2
    assert selected["selected_output_version_id"] == second["output_version_id"]
    post(c, owner, url(first, "select"), selection(first), 409)
    assert c.get(path, headers=owner).json()["selected_version"] == 2

    check, data = track
    post(c, owner, check, {**data, "previous_run_id": first["run_id"], "request_key": str(uuid4())})
    old = c.get(url(first), headers=owner).json()
    assert old["read_only"] and old["selected_version"] == 2
    post(c, owner, url(first, "select"), selection(first, second["output_version_id"]), 409)
    assert c.get(path, headers=owner).json()["selected_version"] == 2


def test_damaged_output_blocks_approval_and_selection(workspace, first, tmp_path):
    c, owner, _, _, pid, _ = workspace
    output = first["output_version_id"]
    file = tmp_path / "files" / "projects" / pid / "track-a" / output / "preview.mp4"
    before = file.read_bytes()
    altered = before[:-1] + bytes([before[-1] ^ 1])
    file.write_bytes(altered)
    post(c, owner, url(first), approval(first), 409)
    file.write_bytes(before)
    post(c, owner, url(first), approval(first))
    file.write_bytes(altered)
    post(c, owner, url(first, "select"), selection(first), 409)


def test_second_revision_remembers_all_earlier_issues(workspace, first, routed, returned):
    c, owner, *_ = workspace
    _, original, _, execute = routed
    patch, first_issue = returned
    job = post(c, owner, url(first, "revisions"), patch, 202)
    second = execute(job["id"])
    more = post(c, owner, url(second), comment(second, 0, 200, "blocker"))
    second_issue = more["events"][0]["id"]
    post(c, owner, url(second), send_back(second))
    fix = {
        **patch,
        **request_for(second),
        "previous_mix_id": second["id"],
        "shots": [{**original["shots"][0], "start_ms": 10}],
    }
    next_job = post(c, owner, url(second, "revisions"), fix, 202)
    third = execute(next_job["id"])
    sheet = c.get(url(third), headers=owner).json()
    assert sheet["parent_version"] == 2
    issues = {
        e["id"]: e["source_version"]
        for e in sheet["parent_events"]
        if e["severity"] in ("change", "blocker")
    }
    assert issues == {first_issue: 1, second_issue: 2}
    post(c, owner, url(third), approval(third, second_issue), 409)
    final = post(c, owner, url(third), approval(third, first_issue, second_issue))
    assert final["mix"]["review_decision"] == "approved"
    assert final["selected_version"] is None
