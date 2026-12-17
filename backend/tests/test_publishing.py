"""Synthetic G2 selections through G3 and local, simulated handoff. No publisher or device."""

import csv
import json
from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from importlib import import_module
from io import BytesIO, StringIO
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import event, inspect, select
from test_renders import ARTIFACTS
from test_title_rewrite import ACCEPT
from test_title_rewrite import gateway as gateway
from test_titles import TAGS, approval, get, other_project, post, render_b, selection, url
from test_titles import analysis as analysis
from test_titles import draft as draft
from test_titles import first as first
from test_titles import locked as locked
from test_titles import plan as plan
from test_titles import routed as routed
from test_titles import setup_story as setup_story
from test_titles import story as story
from test_titles import track as track
from test_titles import upload as upload

from app import publishing
from app.models import AuditEvent, Project, PublishPlan

CHECKS = dict.fromkeys(("video", "account", "copy", "tags", "product", "schedule"), True)
PICK = {"action": "select", "previous_selected_id": None}
TITLE = "A lamp for the reading desk"


def request(**fields):
    return {"request_id": str(uuid4()), **fields}


def schedule(days=3):
    return (datetime.now(timezone(timedelta(hours=8))) + timedelta(days=days)).isoformat()


def proposal(candidate_id, **changes):
    fields = dict(
        candidate_id=candidate_id,
        previous_id=None,
        account="@demo1",
        title=TITLE,
        hashtags=TAGS,
        product_url="https://example.invalid/products/lamp",
        scheduled_at=schedule(),
    )
    return request(**{**fields, **changes})


def approval_data(row):
    return request(digest=row["digest"], checks=CHECKS)


def receipt(item, outcome="success", **changes):
    fields = {k: item[k] for k in ("plan_id", "video_sha256", "caption_sha256")}
    return request(outcome=outcome, **{**fields, **changes})


def select_title(c, owner, pid, oid, **fields):
    path = f"projects/{pid}/titles/candidates"
    data = dict(output_version_id=oid, title="Lamp on the desk", hashtags=TAGS)
    copy = post(c, owner, path, {**data, **fields})
    post(c, owner, f"{path}/{copy['id']}/decision", PICK)
    return copy["id"]


def confirm(c, owner, base, row):
    return post(c, owner, f"{base}/plans/{row['id']}/confirm", approval_data(row))


def approved(c, owner, base, candidate_id, **changes):
    row = post(c, owner, base + "/plans", proposal(candidate_id, **changes), 201)
    return confirm(c, owner, base, row)


@pytest.fixture
def selected_b(workspace, locked, tmp_path, monkeypatch):
    c, owner, _, _, pid, _ = workspace
    # The render stub archives a real one-second synthetic MP4 for the downstream reader.
    monkeypatch.setitem(ARTIFACTS, "video", (tmp_path / "blue.mp4").read_bytes())
    oid = render_b(c, owner, locked)
    candidate_id = select_title(c, owner, pid, oid)
    base = f"projects/{pid}/publishing"
    (source,) = get(c, owner, base)["sources"]
    assert source["line"] == "B" and source["candidate_id"] == candidate_id
    assert source["output_version_id"] == oid and source["version"] == 1
    assert source["video_sha256"] == sha256(ARTIFACTS["video"]).hexdigest()
    assert source["video_size"] == len(ARTIFACTS["video"]) and not source["blockers"]
    return base, candidate_id, oid


def test_a_requires_selected_g2_and_selected_copy_then_freezes_on_switch(workspace, first, routed):
    c, owner, _, _, pid, _ = workspace
    base = f"projects/{pid}/publishing"
    titles = f"projects/{pid}/titles/candidates"
    assert not get(c, owner, base)["sources"]
    post(c, owner, url(first), approval(first))
    assert not get(c, owner, base)["sources"]
    post(c, owner, url(first, "select"), selection(first))
    oid = first["output_version_id"]
    data = dict(output_version_id=oid, title="Pick a desk lamp", hashtags=TAGS)
    candidate = post(c, owner, titles, data)
    assert not get(c, owner, base)["sources"]
    post(c, owner, base + "/plans", proposal(candidate["id"]), 409)
    post(c, owner, f"{titles}/{candidate['id']}/decision", PICK)
    (source,) = get(c, owner, base)["sources"]
    assert source["line"] == "A" and source["candidate_id"] == candidate["id"]
    row = approved(c, owner, base, candidate["id"])
    assert row["line"] == "A" and row["output_version_id"] == oid
    video_path = f"{base}/plans/{row['id']}/video"
    preview = c.get(video_path, headers=owner)
    assert preview.status_code == 200 and "no-store" in preview.headers["cache-control"]
    assert sha256(preview.content).hexdigest() == source["video_sha256"]
    batch = post(c, owner, base + "/exports", request(plan_ids=[row["id"]]), 201)
    download = f"{base}/exports/{batch['id']}/download"
    original_zip = c.get(download, headers=owner).content
    with ZipFile(BytesIO(original_zip)) as archive:
        item = batch["items"][0]
        assert archive.read(f"videos/{item['attempt_id']}.mp4") == preview.content

    path, body, _, execute = routed
    new_mix = {**body, "request_key": str(uuid4()), "previous_mix_id": first["id"]}
    second = execute(post(c, owner, path, new_mix, 202)["id"])
    post(c, owner, url(second), approval(second))
    assert get(c, owner, base)["plans"][0]["status"] == "confirmed"
    post(c, owner, url(second, "select"), selection(second, oid))
    overview = get(c, owner, base)
    assert not overview["sources"] and overview["plans"][0]["status"] == "confirmed"
    assert c.get(download, headers=owner).content == original_zip
    assert c.get(video_path, headers=owner).content == preview.content
    post(c, owner, base + "/plans", proposal(candidate["id"], account="@demo2"), 409)
    post(c, owner, base + "/exports", request(plan_ids=[row["id"]]), 409)
    late = post(c, owner, f"{base}/attempts/{item['attempt_id']}/receipts", receipt(item))
    assert late["status"] == "simulated"
    # Switching G2 again cannot alter a frozen G3 or its handoff.
    post(c, owner, url(first, "select"), selection(first, second["output_version_id"]))
    restored = get(c, owner, base)
    assert restored["sources"][0]["candidate_id"] == candidate["id"]
    assert restored["plans"][0]["status"] == "confirmed"
    assert c.get(download, headers=owner).content == original_zip
    revised = proposal(candidate["id"], previous_id=row["id"])
    fresh = post(c, owner, base + "/plans", revised, 201)
    assert fresh["status"] == "draft" and not fresh["confirmed_at"]
    post(c, owner, base + "/exports", request(plan_ids=[fresh["id"]]), 409)
    assert confirm(c, owner, base, fresh)["status"] == "confirmed"
    assert not get(c, owner, f"projects/{pid}/cost-entries")


def test_b_versioned_g3_is_per_account_and_requires_full_checks(workspace, selected_b):
    c, owner, _, _, pid, _ = workspace
    base, cid, oid = selected_b
    plans = base + "/plans"
    data = proposal(cid)
    one = post(c, owner, plans, data, 201)
    assert one["status"] == "draft" and one["version"] == 1 and not one["confirmed_at"]
    assert one["candidate_id"] == cid and one["output_version_id"] == oid
    assert datetime.fromisoformat(one["scheduled_at"]) == datetime.fromisoformat(
        data["scheduled_at"]
    )
    assert post(c, owner, plans, data, 201)["id"] == one["id"]
    post(c, owner, plans, {**data, "account": "@demo2"}, 409)
    post(c, owner, plans, proposal(cid), 409)
    post(c, owner, base + "/exports", request(plan_ids=[one["id"]]), 409)
    check = f"{plans}/{one['id']}/confirm"
    consent = approval_data(one)
    post(c, owner, check, {**consent, "digest": "a" * 64}, 409)
    for field in CHECKS:
        post(c, owner, check, {**consent, "checks": {**CHECKS, field: False}}, 422)
    post(c, owner, check, {**consent, "checks": {**CHECKS, "video": 1}}, 422)
    confirmed = post(c, owner, check, consent)
    assert confirmed["status"] == "confirmed" and confirmed["confirmed_at"]
    assert post(c, owner, check, consent)["confirmed_at"] == confirmed["confirmed_at"]
    two = approved(c, owner, base, cid, account="@demo2", title="This lamp goes in the bag")
    change = proposal(cid, previous_id=one["id"], title="Fold the lamp", scheduled_at=schedule(4))
    updated = post(c, owner, plans, change, 201)
    assert updated["status"] == "draft" and not updated["confirmed_at"]
    assert updated["root_id"] == one["root_id"] and updated["version"] == 2
    assert updated["previous_id"] == one["id"] and updated["digest"] != one["digest"]
    post(c, owner, plans, {**change, "request_id": str(uuid4())}, 409)
    post(c, owner, base + "/exports", request(plan_ids=[one["id"]]), 409)
    post(c, owner, base + "/exports", request(plan_ids=[updated["id"]]), 409)
    post(c, owner, f"{plans}/{updated['id']}/confirm", approval_data(one), 409)
    assert confirm(c, owner, base, updated)["status"] == "confirmed"
    by_id = {p["id"]: p for p in get(c, owner, base)["plans"]}
    old = by_id[one["id"]]
    assert old["status"] == "superseded" and old["title"] == one["title"]
    assert old["scheduled_at"] == one["scheduled_at"] and old["confirmed_at"]
    assert by_id[two["id"]]["status"] == "confirmed"
    assert by_id[two["id"]]["title"] == two["title"]
    (candidate,) = get(c, owner, f"projects/{pid}/titles")["candidates"]
    assert candidate["id"] == cid and candidate["status"] == "selected"
    assert candidate["title"] == "Lamp on the desk"


def test_final_copy_and_export_validation_cannot_be_bypassed(workspace, selected_b):
    c, owner, *_ = workspace
    base, cid, _ = selected_b
    for change in [
        dict(account=" "),
        dict(scheduled_at="2032-01-01T12:00:00"),
        dict(scheduled_at=(datetime.now(UTC) - timedelta(days=1)).isoformat()),
        dict(product_url="file:///tmp/item"),
        dict(product_url="https://user:pass@example.invalid/shop"),
        dict(title="Restocked at $10"),
        dict(title="治近视"),
        dict(title="Steel cup"),
        dict(title="Steel c\u200dup"),
        dict(title="A lamp to cu\u200dre headaches"),
        dict(title="=1+2"),
        dict(title="Line one\nLine two"),
        dict(hashtags=["#one", "#two"]),
        dict(hashtags=["#Lamp", "#Desk", "#lamp"]),
        dict(status="confirmed"),
    ]:
        post(c, owner, base + "/plans", proposal(cid, **change), 422)
    assert not get(c, owner, base)["plans"]
    row = approved(c, owner, base, cid)
    for ids in ([], [row["id"]] * 2, [str(uuid4()) for _ in range(11)]):
        post(c, owner, base + "/exports", request(plan_ids=ids), 422)
    assert not get(c, owner, base)["batches"]


def test_each_plan_field_change_requires_g3_and_policy_is_rechecked(workspace, selected_b):
    c, owner, _, _, pid, session = workspace
    base, cid, _ = selected_b
    plans = base + "/plans"
    original = proposal(cid)
    current = confirm(c, owner, base, post(c, owner, plans, original, 201))
    for change in [
        {"account": "@different"},
        {"product_url": "https://example.invalid/products/other-lamp"},
        {"scheduled_at": schedule(5)},
        {"hashtags": ["#demo", "#lighting", "#lamp"]},
        {"title": "The reading corner lamp"},
    ]:
        original.update(change, request_id=str(uuid4()), previous_id=current["id"])
        row = post(c, owner, plans, original, 201)
        assert row["digest"] != current["digest"] and row["status"] == "draft"
        assert row["version"] == current["version"] + 1 and not row["confirmed_at"]
        current = confirm(c, owner, base, row)
    with session() as db, db.begin():
        project = db.get_one(Project, UUID(pid))
        project.forbidden = [*project.forbidden, "reading corner"]
    post(c, owner, base + "/exports", request(plan_ids=[current["id"]]), 409)
    assert not get(c, owner, base)["batches"]


def test_batch_preserves_exact_files_rows_and_simulated_results(workspace, selected_b):
    c, owner, _, _, pid, _ = workspace
    base, cid, oid = selected_b
    ledger = f"projects/{pid}/cost-entries"
    before = get(c, owner, ledger)
    accounts = [
        approved(c, owner, base, cid, title='Reading, with a "desk lamp"'),
        approved(c, owner, base, cid, account="@demo2", title="收好台灯"),
    ]
    exports = base + "/exports"
    data = request(plan_ids=[p["id"] for p in accounts])
    batch = post(c, owner, exports, data, 201)
    assert post(c, owner, exports, data, 201) == batch
    post(c, owner, exports, {**data, "plan_ids": data["plan_ids"][1:]}, 409)
    post(c, owner, exports, request(plan_ids=data["plan_ids"]), 409)
    items = batch["items"]
    assert len({i["attempt_id"] for i in items}) == 2
    response = c.get(f"{exports}/{batch['id']}/download", headers=owner)
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert "no-store" in response.headers["cache-control"]
    with ZipFile(BytesIO(response.content)) as archive:
        assert len(archive.namelist()) == 4
        tasks = archive.read("DraftPilot.csv")
        assert tasks.startswith(b"\xef\xbb\xbf")
        reader = csv.DictReader(StringIO(tasks.decode("utf-8-sig")))
        assert reader.fieldnames == ["视频路径", "标题", "标签", "备注"]
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["batch_id"] == batch["id"] and manifest["schema"] == "publish-pack/v1"
        for i, (p, item, task, meta) in enumerate(
            zip(accounts, items, reader, manifest["rows"], strict=True), 1
        ):
            assert item["status"] == "exported" and not item["receipts"]
            assert item["row"] == meta["row"] == i
            assert item["plan_id"] == meta["plan_id"] == p["id"]
            assert item["account"] == p["account"]
            assert meta["output_version_id"] == oid and meta["candidate_id"] == cid
            assert meta["attempt_id"] == item["attempt_id"]
            path = f"videos/{item['attempt_id']}.mp4"
            assert task["视频路径"] == path == meta["video_path"]
            assert task["标题"] == p["title"] and task["标签"] == " ".join(TAGS)
            assert task["备注"] == f"attempt_id={item['attempt_id']}"
            assert archive.read(path) == ARTIFACTS["video"]
            assert meta["video_sha256"] == item["video_sha256"] == p["video_sha256"]
            caption = task["标题"] + "\n\n" + task["标签"]
            assert sha256(caption.encode()).hexdigest() == p["caption_sha256"]
            assert meta["caption_sha256"] == item["caption_sha256"] == p["caption_sha256"]
            for private in (p["account"], p["product_url"], p["scheduled_at"]):
                assert private not in str(task) + str(meta)

    first_item, second_item = items
    inbox = f"{base}/attempts/{first_item['attempt_id']}/receipts"
    ok = receipt(first_item)
    post(c, owner, inbox, {**ok, "outcome": "published"}, 422)
    result = post(c, owner, inbox, ok)
    assert result["status"] == "simulated" and len(result["receipts"]) == 1
    assert post(c, owner, inbox, ok) == result
    post(c, owner, inbox, {**ok, "outcome": "failed"}, 409)
    conflict = post(c, owner, inbox, receipt(first_item, "failed"))
    assert conflict["status"] == "needs_review" and len(conflict["receipts"]) == 2
    # The other row references identical media but a different title for another account.
    inbox = f"{base}/attempts/{second_item['attempt_id']}/receipts"
    mismatch = receipt(second_item, caption_sha256=first_item["caption_sha256"])
    rejected = post(c, owner, inbox, mismatch)
    assert rejected["status"] == "needs_review" and rejected["receipts"][0]["reason"]
    saved = get(c, owner, base)
    assert len(saved["batches"]) == 1 and len(saved["plans"]) == 2
    assert all(i["status"] == "needs_review" for i in saved["batches"][0]["items"])
    assert get(c, owner, ledger) == before


def test_failure_allows_new_attempt_timeout_and_mismatch_do_not(workspace, selected_b):
    c, owner, *_ = workspace
    base, cid, _ = selected_b
    exports = base + "/exports"
    original = approved(c, owner, base, cid)
    ids = [original["id"]]
    first_batch = post(c, owner, exports, request(plan_ids=ids), 201)
    (attempt,) = first_batch["items"]
    path = f"{base}/attempts/{attempt['attempt_id']}/receipts"
    assert post(c, owner, path, receipt(attempt, "failed"))["status"] == "failed"
    retry = post(c, owner, exports, request(plan_ids=ids), 201)
    (second,) = retry["items"]
    assert second["attempt_id"] != attempt["attempt_id"] and retry["id"] != first_batch["id"]
    path = f"{base}/attempts/{second['attempt_id']}/receipts"
    timeout = receipt(second, "timeout")
    waiting = post(c, owner, path, timeout)
    assert waiting["status"] == "needs_review" and waiting["receipts"][0]["reason"]
    assert post(c, owner, path, timeout) == waiting
    post(c, owner, exports, request(plan_ids=ids), 409)
    assert post(c, owner, path, receipt(second))["status"] == "needs_review"
    page = get(c, owner, base)
    attempts = {i["attempt_id"]: i for b in page["batches"] for i in b["items"]}
    assert len(attempts) == len(page["batches"]) == 2
    assert attempts[attempt["attempt_id"]]["status"] == "failed"
    assert len(attempts[second["attempt_id"]]["receipts"]) == 2
    for index, invalid in enumerate([dict(video_sha256="0" * 64), dict(plan_id=str(uuid4()))], 2):
        extra = approved(c, owner, base, cid, account=f"@demo{index}")
        task = post(c, owner, exports, request(plan_ids=[extra["id"]]), 201)["items"][0]
        path = f"{base}/attempts/{task['attempt_id']}/receipts"
        rejected = post(c, owner, path, receipt(task, **invalid))
        assert rejected["status"] == "needs_review" and rejected["receipts"][0]["reason"]


def test_late_success_after_retry_flags_both_attempts_but_not_other_plans(workspace, selected_b):
    c, owner, *_ = workspace
    base, cid, _ = selected_b
    first_plan = approved(c, owner, base, cid)
    other_plan = approved(c, owner, base, cid, account="@demo2")
    exports = base + "/exports"
    ids = [first_plan["id"]]
    old = post(c, owner, exports, request(plan_ids=ids), 201)["items"][0]
    old_inbox = f"{base}/attempts/{old['attempt_id']}/receipts"
    assert post(c, owner, old_inbox, receipt(old, "failed"))["status"] == "failed"
    retry = request(plan_ids=[*ids, other_plan["id"]])
    new, unrelated = post(c, owner, exports, retry, 201)["items"]
    late = receipt(old, "success")
    result = post(c, owner, old_inbox, late)
    assert result["status"] == "needs_review" and len(result["receipts"]) == 2
    assert post(c, owner, old_inbox, late) == result
    page = get(c, owner, base)
    attempts = {i["attempt_id"]: i for b in page["batches"] for i in b["items"]}
    assert attempts[new["attempt_id"]]["status"] == "needs_review"
    assert attempts[unrelated["attempt_id"]]["status"] == "exported"
    new_inbox = f"{base}/attempts/{new['attempt_id']}/receipts"
    assert post(c, owner, new_inbox, receipt(new))["status"] == "needs_review"
    post(c, owner, exports, request(plan_ids=ids), 409)


def test_preselection_change_keeps_existing_g3_and_requires_new_g3_on_revision(
    workspace, selected_b
):
    c, owner, _, _, pid, _ = workspace
    base, cid, oid = selected_b
    original = approved(c, owner, base, cid)
    replaced = select_title(
        c, owner, pid, oid, previous_id=cid, was_selected=True, title="A portable lamp"
    )
    (old,) = get(c, owner, base)["plans"]
    assert old == original and old["status"] == "confirmed"
    post(c, owner, base + "/exports", request(plan_ids=[old["id"]]), 201)
    post(c, owner, base + "/plans", proposal(cid, account="@demo2"), 409)
    updated = proposal(replaced, previous_id=old["id"], title="A portable lamp")
    fresh = post(c, owner, base + "/plans", updated, 201)
    assert fresh["version"] == 2 and fresh["status"] == "draft"
    assert fresh["candidate_id"] == replaced and fresh["output_version_id"] == oid
    assert fresh["digest"] != original["digest"]
    assert confirm(c, owner, base, fresh)["status"] == "confirmed"


def test_same_size_tamper_prevents_partial_export_and_download(
    workspace, locked, selected_b, tmp_path
):
    c, owner, _, _, pid, _ = workspace
    base, cid, _ = selected_b
    good = approved(c, owner, base, cid)
    other_oid = render_b(c, owner, locked)
    second = select_title(c, owner, pid, other_oid)
    draft_plan = post(c, owner, base + "/plans", proposal(second, account="@demo2"), 201)
    path = tmp_path / "files" / "projects" / pid / "deliveries" / other_oid / "final.mp4"
    raw = path.read_bytes()
    damaged = raw[:-1] + bytes([raw[-1] ^ 1])
    path.write_bytes(damaged)
    plan_path = f"{base}/plans/{draft_plan['id']}"
    assert c.get(plan_path + "/video", headers=owner).status_code == 409
    post(c, owner, plan_path + "/confirm", approval_data(draft_plan), 409)
    path.write_bytes(raw)
    confirmed = confirm(c, owner, base, draft_plan)
    export = request(plan_ids=[good["id"], confirmed["id"]])
    path.write_bytes(damaged)
    post(c, owner, base + "/exports", export, 409)
    assert not get(c, owner, base)["batches"]
    path.write_bytes(raw)
    batch = post(c, owner, base + "/exports", export, 201)
    video = plan_path + "/video"
    download = f"{base}/exports/{batch['id']}/download"
    part = c.get(video, headers={**owner, "Range": "bytes=18-63"})
    assert part.status_code == 206 and part.content == raw[18:64]
    for broken in (damaged, raw[:-1], None):
        if broken is None:
            path.unlink()
        else:
            path.write_bytes(broken)
        for endpoint in (video, download):
            failed = c.get(endpoint, headers={**owner, "Range": "bytes=0-63"})
            assert failed.status_code == 409
            assert failed.headers["content-type"] == "application/json"


def test_project_and_role_scope_on_all_publish_actions(workspace, selected_b):
    c, owner, guest, name, pid, _ = workspace
    base, cid, _ = selected_b
    assert c.get(base).status_code == 401
    assert c.get(base, headers=guest).status_code == 404
    row = approved(c, owner, base, cid)
    export = request(plan_ids=[row["id"]])
    batch = post(c, owner, base + "/exports", export, 201)
    task = batch["items"][0]
    download = f"/exports/{batch['id']}/download"
    plan_path = f"/plans/{row['id']}"
    inbox = f"/attempts/{task['attempt_id']}/receipts"
    other = other_project(c, owner).removesuffix("/titles") + "/publishing"
    assert c.get(other + download, headers=owner).status_code == 404
    assert c.get(other + plan_path + "/video", headers=owner).status_code == 404
    post(c, owner, other + plan_path + "/confirm", approval_data(row), 404)
    post(c, owner, other + inbox, receipt(task), 404)
    post(c, owner, other + "/exports", export, 404)
    assert not get(c, owner, other)["plans"]

    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "member"}).raise_for_status()
    assert len(get(c, guest, base)["plans"]) == 1
    assert c.get(base + plan_path + "/video", headers=guest).status_code == 200
    post(c, guest, base + "/plans", proposal(cid, account="@demo2"), 403)
    post(c, guest, base + plan_path + "/confirm", approval_data(row), 403)
    post(c, guest, base + "/exports", export, 403)
    post(c, guest, base + inbox, receipt(task), 403)
    assert c.get(base + download, headers=guest).status_code == 403
    c.put(members, headers=owner, json={"username": name, "role": "editor"}).raise_for_status()
    assert c.get(base + download, headers=guest).status_code == 200
    assert post(c, guest, base + inbox, receipt(task))["status"] == "simulated"
    c.delete(f"{members}/{name}", headers=owner).raise_for_status()
    assert c.get(base + download, headers=guest).status_code == 404


@pytest.mark.parametrize("result", ["confirmed_sent", "retry_allowed"])
def test_manual_resolution_is_audited_and_never_dispatches(workspace, selected_b, result):
    c, owner, guest, username, pid, session = workspace
    base, cid, _ = selected_b
    plan = approved(c, owner, base, cid)
    exports = base + "/exports"
    ids = [plan["id"]]
    (attempt,) = post(c, owner, exports, request(plan_ids=ids), 201)["items"]
    path = f"{base}/attempts/{attempt['attempt_id']}"
    resolve = path + "/resolve"
    body = request(outcome=result, reason="人工核对交接记录")
    post(c, owner, resolve, body, 409)
    post(c, owner, path + "/receipts", receipt(attempt, "timeout"))
    member = {"username": username, "role": "member"}
    assert c.put(f"projects/{pid}/members", headers=owner, json=member).status_code == 204
    post(c, guest, resolve, body, 403)
    post(c, owner, resolve, {**body, "reason": " "}, 422)
    post(c, owner, resolve, {**body, "outcome": "success"}, 422)
    closed = post(c, owner, resolve, body)
    assert closed["status"] == result and len(closed["receipts"]) == 2
    assert {r["outcome"] for r in closed["receipts"]} == {"timeout", result}
    assert post(c, owner, resolve, body) == closed
    post(c, owner, resolve, {**body, "reason": "不同依据"}, 409)
    post(c, owner, resolve, {**body, "request_id": str(uuid4())}, 409)
    assert len(get(c, owner, base)["batches"]) == 1
    with session() as db:
        event = db.scalars(select(AuditEvent).filter_by(request_key=body["request_id"])).one()
        assert event.details["operation"] == "resolve" and event.details["result"] == result
        assert event.details["reason"] == body["reason"] and event.actor_id
        assert event.details["resource"] == attempt["attempt_id"]
    if result == "confirmed_sent":
        post(c, owner, exports, request(plan_ids=ids), 409)
        post(c, owner, path + "/receipts", receipt(attempt), 409)
    else:
        (retry,) = post(c, owner, exports, request(plan_ids=ids), 201)["items"]
        assert retry["attempt_id"] != attempt["attempt_id"]
        late = post(c, owner, path + "/receipts", receipt(attempt))
        assert late["status"] == "needs_review"
        assert all(
            b["items"][0]["status"] == "needs_review" for b in get(c, owner, base)["batches"]
        )


def test_summary_preview_and_download_never_request_row_locks(workspace, selected_b):
    c, owner, _, _, pid, session = workspace
    base, cid, _ = selected_b
    plan = approved(c, owner, base, cid)
    batch = post(c, owner, base + "/exports", request(plan_ids=[plan["id"]]), 201)
    paths = [
        f"projects/{pid}/cost-summary",
        f"projects/{pid}/cost-budget",
        f"{base}/plans/{plan['id']}/video",
        f"{base}/exports/{batch['id']}/download",
    ]
    statements = []

    def track(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(" ".join(statement.upper().split()))

    with session() as db:
        connection = db.get_bind()
        event.listen(connection, "before_cursor_execute", track)
        try:
            for path in paths:
                statements.clear()
                assert c.get(path, headers=owner).status_code == 200
                assert statements
                for query in statements:
                    for lock in ("FOR UPDATE", "FOR NO KEY UPDATE", "FOR SHARE", "FOR KEY SHARE"):
                        assert lock not in query, (path, query)
            if connection.dialect.name == "postgresql":
                # Positive control: the same accounting path still locks on a write.
                statements.clear()
                data = {"limit_cents": 500}
                assert c.put(paths[1], headers=owner, json=data).status_code == 200
                assert any("FOR UPDATE" in sql and "COST_BUDGETS" in sql for sql in statements)
        finally:
            event.remove(connection, "before_cursor_execute", track)


def roundtrip_old_plan(session, plan_id):
    """Round-trip real G3 rows inside the fixture's rolled-back transaction."""
    with session() as db, db.begin():
        connection = db.connection()
        if connection.dialect.name != "postgresql":
            return
        migration = import_module("migrations.versions.0018_publish_snapshot")
        row = db.get_one(PublishPlan, UUID(plan_id))
        original = row.snapshot, row.digest, row.video_storage_key, row.confirmed_at
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
            columns = inspect(connection).get_columns("publish_plans")
            assert "video_storage_key" not in {c["name"] for c in columns}
            migration.upgrade()
        db.refresh(row)
        assert (row.snapshot, row.digest, row.video_storage_key, row.confirmed_at) == original


def test_new_preflight_keeps_a_g3_and_historical_csv(workspace, first, track):
    c, owner, _, _, pid, session = workspace
    base = f"projects/{pid}/publishing"
    oid = first["output_version_id"]
    post(c, owner, url(first), approval(first))
    post(c, owner, url(first, "select"), selection(first))
    cid = select_title(c, owner, pid, oid)
    original = approved(c, owner, base, cid)
    check, data = track
    next_run = post(
        c, owner, check, {**data, "request_key": str(uuid4()), "previous_run_id": first["run_id"]}
    )
    assert next_run["version"] == 2
    roundtrip_old_plan(session, original["id"])
    center = get(c, owner, base)
    assert center["plans"] == [original] and not center["sources"]
    post(c, owner, base + "/plans", proposal(cid, account="@another"), 409)
    library = f"projects/{pid}/titles"
    (old,) = get(c, owner, library)["outputs"]
    assert old["historical"] and old["output_version_id"] == oid
    assert c.get(f"{library}/export?output_version_id={oid}", headers=owner).status_code == 200
    batch = post(c, owner, base + "/exports", request(plan_ids=[original["id"]]), 201)
    response = c.get(f"{base}/exports/{batch['id']}/download", headers=owner)
    assert response.status_code == 200
    with session() as db:
        plan = db.get_one(PublishPlan, UUID(original["id"]))
        assert plan.video_storage_key == f"projects/{pid}/track-a/{oid}/preview.mp4"
        assert plan.video_storage_key not in json.dumps(center)
        with ZipFile(BytesIO(response.content)) as archive:
            assert all(
                plan.video_storage_key.encode() not in archive.read(f) for f in archive.namelist()
            )


def test_ai_adoption_does_not_change_either_account(
    workspace, locked, gateway, monkeypatch, tmp_path
):
    c, owner, _, _, pid, _ = workspace
    monkeypatch.setitem(ARTIFACTS, "video", (tmp_path / "blue.mp4").read_bytes())
    oid = render_b(c, owner, locked)
    path, data, execute, _, _ = gateway(oid, True)
    cid = path.split("/")[-2]
    base = f"projects/{pid}/publishing"
    one = approved(c, owner, base, cid)
    two = approved(c, owner, base, cid, account="@other", title="Keep my version")
    job = post(c, owner, path, data, 202)
    execute()
    decision = path + "/" + job["id"] + "/decision"
    result = post(c, owner, decision, {**ACCEPT, "was_selected": True})
    assert result["result_candidate_id"] != cid
    after = get(c, owner, base)
    assert not after["sources"]
    assert {p["id"]: p for p in after["plans"]} == {one["id"]: one, two["id"]: two}
    post(c, owner, base + "/exports", request(plan_ids=[one["id"], two["id"]]), 201)


def test_replay_after_expiry_and_explicit_revision_is_byte_identical(
    workspace, selected_b, monkeypatch
):
    c, owner, _, _, pid, session = workspace
    base, cid, oid = selected_b
    first = approved(c, owner, base, cid)
    second = approved(c, owner, base, cid, account="@other", title="Second caption")
    exports = base + "/exports"
    batch = post(c, owner, exports, request(plan_ids=[second["id"], first["id"]]), 201)
    url = f"{exports}/{batch['id']}/download"
    original = c.get(url, headers=owner)
    assert original.status_code == 200
    roundtrip_old_plan(session, first["id"])
    path = f"projects/{pid}/titles/candidates"
    other = post(c, owner, path, dict(output_version_id=oid, title="New title", hashtags=TAGS))
    post(c, owner, f"{path}/{other['id']}/decision", {**PICK, "previous_selected_id": cid})
    assert all(plan["status"] == "confirmed" for plan in get(c, owner, base)["plans"])
    new = approved(c, owner, base, other["id"], previous_id=first["id"], title="New title")
    with monkeypatch.context() as patch:
        future = datetime.now(UTC) + timedelta(days=10)
        patch.setattr(publishing, "now", lambda: future)
        post(c, owner, exports, request(plan_ids=[new["id"]]), 409)
        replay = c.get(url, headers=owner)
        assert replay.status_code == 200 and replay.content == original.content
    with session() as db, db.begin():
        plan = db.get_one(PublishPlan, UUID(first["id"]))
        assert plan.video_storage_key == f"projects/{pid}/deliveries/{oid}/final.mp4"
        plan.video_storage_key = f"projects/{uuid4()}/deliveries/{oid}/final.mp4"
    assert c.get(url, headers=owner).status_code == 409


def test_objective_title_at_g3_still_respects_project_policy(workspace, selected_b):
    c, owner, _, _, pid, session = workspace
    base, cid, _ = selected_b
    text = "12 inch nonslip base fits a leakproof case"
    plan = approved(c, owner, base, cid, title=text)
    with session() as db, db.begin():
        project = db.get_one(Project, UUID(pid))
        project.pack_config = {"banned_words": ["non-slip"]}
        project.forbidden = ["sponsored"]
    for bad in [text, "Sponsored video", "=SUM(1)", "+danger", "@cmd"]:
        post(c, owner, base + "/plans", proposal(cid, title=bad, account="@other"), 422)
    post(c, owner, base + "/exports", request(plan_ids=[plan["id"]]), 409)
