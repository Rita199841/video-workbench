"""Project title library and version-specific copy, with synthetic A and B outputs."""

import csv
from io import StringIO
from uuid import uuid4

from test_render_reviews import event
from test_renders import analysis as analysis
from test_renders import draft as draft
from test_renders import locked as locked
from test_renders import setup_story as setup_story
from test_renders import story as story
from test_track_a_review import approval, post, selection, url
from test_track_a_review import first as first
from test_track_a_review import plan as plan
from test_track_a_review import routed as routed
from test_track_a_review import track as track
from test_track_a_review import upload as upload

TAGS = ["#desk", "#lamp", "#demo"]
HISTORY = (
    "\ufefftitle_id,title,hook_family,hashtags,product_id,source_video_id,views,ctr,gmv\n"
    "T1,Pick a spot for a lamp,直述描述,#desk #lamp #demo,lamp,V1,23,0,0\n"
    "T2,随身带走便携灯,直述描述,#desk #lamp #demo,lamp,V2,9,,\n"
    "T3,Cup on the desk,直述描述,#cup #demo #desk,cup,V3,5000,0.9,1000\n"
    "T4,,直述描述,#demo,,V4,0,,\n"
)
COLUMNS = "edit_id,title_id,title,hook_family,hashtags,ref_title_id,note\n"


def get(client, owner, path):
    result = client.get(path, headers=owner)
    assert result.status_code == 200, result.text
    return result.json()


def other_project(client, owner):
    project = post(client, owner, "projects", {"name": "水杯", "product": "cup"}, 201)
    return f"projects/{project['id']}/titles"


def test_shared_library_role_scope_and_source_metrics(workspace):
    c, owner, guest, name, pid, _ = workspace
    path = f"projects/{pid}/titles"
    upload_path = f"{path}/import"
    history = {"kind": "history", "content": HISTORY}
    assert c.get(path).status_code == 401
    assert c.get(f"{path}/history", headers=guest).status_code == 404
    post(c, guest, upload_path, history, 404)

    members = f"projects/{pid}/members"
    c.put(members, headers=owner, json={"username": name, "role": "member"}).raise_for_status()
    assert get(c, guest, path)["stats"]["history"] == 0
    post(c, guest, upload_path, history, 403)
    c.put(members, headers=owner, json={"username": name, "role": "editor"}).raise_for_status()

    batch = post(c, guest, upload_path, history)
    assert batch["imported"] == 4
    repeated = post(c, owner, upload_path, history)
    assert repeated["batch_id"] == batch["batch_id"]
    assert (repeated["imported"], repeated["skipped"]) == (0, 4)
    for kind, content in [
        ("patterns", "pattern_id,hook_family,template\nP1,直述描述,A desk idea\n"),
        ("tags", "tag,category_code\n#desk,SCN\n"),
    ]:
        assert post(c, guest, upload_path, {"kind": kind, "content": content})["imported"] == 1
    page = get(c, owner, path)
    assert page["stats"] == {"history": 4, "patterns": 1, "tags": 1, "pairs": 0, "distinct": 0}
    assert page["patterns"][0]["pattern_id"] == "P1"
    assert page["tags"][0]["category_code"] == "SCN"
    assert set(page["products"]) == {"lamp", "cup", ""}
    data = get(c, guest, f"{path}/history?sort=views&product_id=lamp")
    zero, unknown = data["items"]
    assert data["total"] == 2 and zero["source_video_id"] == "V1"
    assert zero["ctr"] == zero["gmv"] == 0 and unknown["ctr"] is unknown["gmv"] is None
    assert get(c, guest, f"{path}/history?q=spot")["items"] == [zero]
    assert get(c, guest, f"{path}/history?product_id=")["items"][0]["title"] == ""
    assert get(c, guest, f"{path}/history?sort=views&offset=1&limit=1")["items"] == [zero]
    other = other_project(c, owner)
    assert not get(c, owner, f"{other}/history")["items"]
    assert post(c, owner, f"{other}/import", history)["batch_id"] != batch["batch_id"]
    c.delete(f"{members}/{name}", headers=owner).raise_for_status()
    assert c.get(path, headers=guest).status_code == 404


def test_track_a_matched_only_after_selected_and_frozen_on_new_preflight(workspace, first, track):
    c, owner, _, _, pid, _ = workspace
    path = f"projects/{pid}/titles"
    output = first["output_version_id"]
    data = {"output_version_id": output, "product_id": "lamp"}
    post(c, owner, f"{path}/import", {"kind": "history", "content": HISTORY})
    post(c, owner, f"{path}/match", data, 409)
    post(c, owner, url(first), approval(first))
    assert not get(c, owner, path)["outputs"]
    post(c, owner, f"{path}/match", data, 409)
    post(c, owner, url(first, "select"), selection(first))
    post(c, owner, f"{path}/match", {**data, "product_id": "cup"}, 422)
    assert post(c, owner, f"{path}/match", data)["added"] > 0
    assert post(c, owner, f"{path}/match", data)["added"] == 0
    page = get(c, owner, path)
    (video,) = page["outputs"]
    assert video["line"] == "A" and video["output_version_id"] == output
    assert "Pick a spot" in " ".join(video["evidence"])
    assert all(d["reference"]["product_id"] == "lamp" for d in page["candidates"])
    candidate = next(d for d in page["candidates"] if d["reference"]["title_id"] == "T1")
    assert candidate["source"] == "match" and candidate["reason"] and candidate["evidence"]
    decision = f"{path}/candidates/{candidate['id']}/decision"
    choose = {"action": "select", "previous_selected_id": None}
    post(c, owner, decision, choose, 422)
    post(c, owner, decision, {**choose, "confirmed_product_id": "cup"}, 422)
    assert (
        post(c, owner, decision, {**choose, "confirmed_product_id": "lamp"})["status"] == "selected"
    )

    check, preflight = track
    post(
        c,
        owner,
        check,
        {**preflight, "request_key": str(uuid4()), "previous_run_id": first["run_id"]},
    )
    frozen = get(c, owner, path)
    assert frozen["stats"]["pairs"] == frozen["stats"]["distinct"] == 0
    (prior,) = frozen["outputs"]
    assert prior["historical"] and prior["output_version_id"] == output
    assert frozen["candidates"]
    exported = c.get(f"{path}/export?output_version_id={output}", headers=owner)
    assert exported.status_code == 200 and candidate["title"] in exported.text
    post(c, owner, f"{path}/match", data, 409)
    post(c, owner, decision, {"action": "unselect", "previous_selected_id": candidate["id"]}, 409)


def render_b(client, owner, locked):
    path, body, _, _, execute = locked
    job = post(client, owner, path, {**body, "request_key": str(uuid4())}, 202)
    result = execute(job["id"])
    post(client, owner, f"renders/{job['id']}/review", event(result, "approved"))
    return result["output_version_id"]


def test_b_reference_identity_and_product_binding(workspace, locked):
    c, owner, _, _, pid, _ = workspace
    output = render_b(c, owner, locked)
    path = f"projects/{pid}/titles"
    other = other_project(c, owner)
    data = {"kind": "history", "content": HISTORY}
    post(c, owner, f"{other}/import", data)
    batch = post(c, owner, f"{path}/import", data)
    match = {"output_version_id": output, "product_id": "lamp"}
    assert post(c, owner, f"{path}/match", match)["added"] > 0
    page = get(c, owner, path)
    (video,) = page["outputs"]
    assert video["line"] == "B" and "随身带走" in " ".join(video["evidence"])
    assert any("随身带走" in d["evidence"] for d in page["candidates"])
    manual = {"output_version_id": output, "title": "A desk idea", "hashtags": TAGS}
    foreign = get(c, owner, f"{other}/history?q=spot")["items"][0]
    post(c, owner, f"{path}/candidates", {**manual, "reference_id": foreign["id"]}, 404)
    cup = get(c, owner, f"{path}/history?product_id=cup")["items"][0]
    draft = post(c, owner, f"{path}/candidates", {**manual, "reference_id": cup["id"]})
    choose = {"action": "select", "previous_selected_id": None, "confirmed_product_id": "cup"}
    post(c, owner, f"{path}/candidates/{draft['id']}/decision", choose, 422)
    post(c, owner, f"{other}/candidates/{draft['id']}/decision", choose, 404)

    # The same partner title number can be assigned to a different reference in another batch.
    revised = HISTORY.replace("Pick a spot", "A new place").replace("V1,", "V5,")
    post(c, owner, f"{path}/import", {**data, "content": revised})
    request = {
        "kind": "candidates",
        "edit_id": "E1",
        "output_version_id": output,
        "content": COLUMNS + "E1,C1,Desk ideas,直述描述,#lamp #desk #demo,T1,\n",
    }
    post(c, owner, f"{path}/import", request, 422)
    request["reference_batch_id"] = batch["batch_id"]
    broken = request["content"] + "E1,C2,Lamp,直述描述,#lamp #desk #demo,unknown,\n"
    post(c, owner, f"{path}/import", {**request, "content": broken}, 422)
    assert not any(d["source"] == "import" for d in get(c, owner, path)["candidates"])
    post(c, owner, f"{path}/import", request)
    item = next(d for d in get(c, owner, path)["candidates"] if d["source"] == "import")
    assert item["reference"]["source_video_id"] == "V1"
    assert item["reference"]["batch_id"] == batch["batch_id"]
    assert item["reference"]["id"] != foreign["id"]
    post(c, owner, f"{path}/candidates", manual)
    exported = c.get(f"{path}/export?output_version_id={output}", headers=owner)
    rows = list(csv.DictReader(StringIO(exported.content.decode("utf-8-sig"))))
    assert len(rows) >= 3
    assert {r["edit_id"] for r in rows} == {"E1"}


def test_seven_column_pairs_are_scoped_to_each_output_and_counted_once(workspace, locked):
    c, owner, _, _, pid, _ = workspace
    path = f"projects/{pid}/titles"
    outputs = [render_b(c, owner, locked) for _ in range(5)]
    content = COLUMNS + "".join(
        f"E{i},C{j},Idea {j},直述描述,#lamp #desk #demo,,note\n" for i in range(5) for j in range(5)
    )
    for i, output in enumerate(outputs):
        data = {
            "kind": "candidates",
            "content": content,
            "edit_id": f"E{i}",
            "output_version_id": output,
        }
        assert post(c, owner, f"{path}/import", data)["imported"] == 5
    repeated = post(c, owner, f"{path}/import", data)
    assert (repeated["imported"], repeated["skipped"]) == (0, 5)
    page = get(c, owner, path)
    assert (page["stats"]["pairs"], page["stats"]["distinct"]) == (25, 5)
    rows = page["candidates"]
    assert len({row["id"] for row in rows}) == 25
    for i, output in enumerate(outputs):
        group = [row for row in rows if row["output_version_id"] == output]
        assert len(group) == 5 and all(row["edit_id"] == f"E{i}" for row in group)
        item = next(row for row in group if row["title_id"] == "C0")
        assert item["batch_id"] and item["warnings"]
        post(
            c,
            owner,
            f"{path}/candidates/{item['id']}/decision",
            {"action": "select", "previous_selected_id": None},
        )
    selected = [d for d in get(c, owner, path)["candidates"] if d["status"] == "selected"]
    assert len(selected) == 5 and all(d["uses"] == 5 for d in selected)
    exported = c.get(f"{path}/export?output_version_id={outputs[0]}", headers=owner)
    assert exported.status_code == 200 and exported.headers["content-type"].startswith("text/csv")
    reader = csv.DictReader(StringIO(exported.content.decode("utf-8-sig")))
    assert reader.fieldnames == COLUMNS.strip().split(",")
    assert {(r["edit_id"], r["title_id"], r["title"]) for r in reader} == {
        ("E0", f"C{j}", f"Idea {j}") for j in range(5)
    }


def test_manual_revisions_drop_selection_and_recheck_facts(workspace, locked):
    c, owner, guest, name, pid, _ = workspace
    output = render_b(c, owner, locked)
    path = f"projects/{pid}/titles"
    save = f"{path}/candidates"
    data = {"title": "A desk idea", "hashtags": TAGS, "output_version_id": output}

    def decide(item, action="select", previous=None, expected=200):
        body = {"action": action, "previous_selected_id": previous}
        return post(c, owner, f"{save}/{item['id']}/decision", body, expected)

    for change in [{"title": "  "}, {"title": "a" * 161}, {"hashtags": TAGS[:2]}]:
        post(c, owner, save, {**data, **change}, 422)
    for title in ("Just restocked", "治近视"):
        risky = post(c, owner, save, {**data, "title": title})
        assert risky["blockers"]
        decide(risky, expected=422)
        assert decide(risky, "archive")["status"] == "archived"
        decide(risky, expected=409)

    original = post(c, owner, save, data)
    c.put(
        f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"}
    ).raise_for_status()
    post(c, guest, save, data, 403)
    choose = {"action": "select", "previous_selected_id": None}
    post(c, guest, f"{save}/{original['id']}/decision", choose, 403)
    assert original["version"] == 1 and decide(original)["status"] == "selected"
    rewrite = {**data, "previous_id": original["id"], "title": "Another desk idea"}
    post(c, owner, save, rewrite, 409)
    rewrite["was_selected"] = True
    latest = post(c, owner, save, rewrite)
    assert latest["version"] == 2 and latest["status"] == "active"
    assert latest["previous_id"] == original["id"] != latest["id"]
    post(c, owner, save, {**rewrite, "title": "Concurrent change"}, 409)
    decide(original, expected=409)
    page = get(c, owner, path)
    old = next(d for d in page["candidates"] if d["id"] == original["id"])
    assert old["status"] == "superseded" and old["title"] == data["title"]
    assert page["stats"]["pairs"] == 1
    assert decide(latest)["uses"] == 1
    alternative = post(c, owner, save, {**data, "title": "My workspace"})
    decide(alternative, expected=409)
    decide(alternative, previous=latest["id"])
    active = get(c, owner, path)["candidates"]
    assert [d["id"] for d in active if d["status"] == "selected"] == [alternative["id"]]
    decide(alternative, "archive", alternative["id"], 409)
    decide(alternative, "unselect", alternative["id"])
    decide(alternative, "archive")
    assert get(c, owner, path)["stats"]["pairs"] == 1


def test_match_replenishes_only_vacant_slots(workspace, locked):
    c, owner, _, _, pid, _ = workspace
    output = render_b(c, owner, locked)
    path = f"projects/{pid}/titles"
    request = {"output_version_id": output, "product_id": "lamp"}
    records = "title_id,title,product_id,gmv\n" + "".join(
        f"T{i},Desk lamp {i},lamp,{i}\n" for i in range(8)
    )
    post(c, owner, f"{path}/import", {"kind": "history", "content": records})
    assert post(c, owner, f"{path}/match", request)["added"] == 5
    assert post(c, owner, f"{path}/match", request)["added"] == 0
    item = get(c, owner, path)["candidates"][0]
    post(
        c,
        owner,
        f"{path}/candidates/{item['id']}/decision",
        {"action": "archive", "previous_selected_id": None},
    )
    assert post(c, owner, f"{path}/match", request)["added"] == 1
    page = get(c, owner, path)
    assert page["stats"]["pairs"] == 5
    assert len({r["title"] for r in page["candidates"]}) == 6
