"""Both G2 routes use the same project library. All renders and history are fictional."""

import csv
from io import StringIO
from uuid import UUID, uuid4

from sqlalchemy import select
from test_render_reviews import event
from test_renders import confirm, request_for
from test_storyboard import reconcile
from test_titles import (
    HISTORY,
    TAGS,
    approval,
    get,
    other_project,
    post,
    render_b,
    selection,
    url,
)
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

from app import title_production
from app.harness import renders
from app.integrations.storage import LocalStorage
from app.integrations.title_generation import FAMILIES
from app.integrations.titles import normalize
from app.models import Project, RenderRun, TitleResource, TrackAMix, TrackARun


def request(*ids, mode="generate", **fields):
    return {"output_version_ids": list(ids), "request_key": str(uuid4()), "mode": mode, **fields}


def test_classification_on_old_and_new_history(workspace):
    c, owner, _, _, pid, session = workspace
    library = f"projects/{pid}/titles"
    csv_text = (
        "title_id,title,hook_family,product_id\n"
        "T1,Wow a desk lamp,,lamp\nT2,Reading light,Other,lamp\n"
    )
    data = {"content": csv_text, "kind": "history"}
    post(c, owner, f"{library}/import", data)
    (row,) = get(c, owner, f"{library}/history?family=体验赞叹")["items"]
    assert row["original_family"] == ""
    with session() as db, db.begin():
        db.get_one(TitleResource, UUID(row["id"])).family = None  # Simulate a pre-0013 import.
    assert get(c, owner, f"{library}/history?family=体验赞叹")["total"] == 1
    action = f"{library}/history/{row['id']}/family"
    post(c, owner, action, {"hook_family": "促销行动"})
    assert get(c, owner, f"{library}/history?family=促销行动")["items"][0]["id"] == row["id"]
    assert get(c, owner, f"{library}/history?q=促销行动")["total"] == 1
    assert post(c, owner, f"{library}/import", data)["skipped"] == 2
    assert post(c, owner, action, {"hook_family": ""})["hook_family"] == "体验赞叹"
    post(c, owner, action, {"hook_family": "其他"}, 422)
    post(
        c, owner, f"{other_project(c, owner)}/history/{row['id']}/family", {"hook_family": ""}, 404
    )


def test_a_generation_provenance_and_atomic_replay(workspace, first, track):
    c, owner, guest, name, pid, _ = workspace
    path = f"projects/{pid}/titles"
    generate = f"{path}/generate"
    oid = first["output_version_id"]
    req = request(oid)
    post(c, owner, generate, req, 409)
    post(c, owner, url(first), approval(first))
    post(c, owner, generate, req, 409)
    post(c, owner, url(first, "select"), selection(first))
    c.put(
        f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"}
    ).raise_for_status()
    post(c, guest, generate, req, 403)
    post(c, owner, generate, request(oid, oid), 422)
    post(c, owner, generate, request(oid, str(uuid4())), 409)
    post(c, owner, generate, request(oid, product_id="cup"), 422)
    assert get(c, owner, path)["candidates"] == []
    first_batch = post(c, owner, generate, req)
    added = first_batch["results"][0]["added"]
    assert 1 <= added <= 5 and first_batch["results"][0]["reason"]
    assert post(c, owner, generate, req) == {**first_batch, "replayed": True}
    post(c, owner, generate, {**req, "mode": "regenerate"}, 409)
    page = get(c, guest, path)
    assert len(page["candidates"]) == added
    for item in page["candidates"]:
        trace = item["generation"]
        assert trace["batch_id"] == first_batch["batch_id"] and oid in trace["source_version"]
        point = trace["point"]
        assert point in page["outputs"][0]["points"]
        assert point["asset_version_id"] == first["shots"][point["slot"] - 1]["asset_version_id"]
        assert item["hook_family"] in FAMILIES and not item["blockers"]
    supplement = post(c, owner, generate, request(oid, mode="supplement"))
    assert supplement["results"][0]["added"] == 0
    check, body = track
    post(c, owner, check, {**body, "request_key": str(uuid4()), "previous_run_id": first["run_id"]})
    post(c, owner, generate, request(oid), 409)
    assert get(c, owner, path)["stats"]["pairs"] == 0


def test_b_regenerate_protects_preselection_and_manual_copy(workspace, locked):
    c, owner, _, _, pid, _ = workspace
    path = f"projects/{pid}/titles"
    oid = render_b(c, owner, locked)
    post(c, owner, f"{path}/import", {"kind": "history", "content": HISTORY})
    post(
        c,
        owner,
        f"{path}/import",
        {
            "kind": "patterns",
            "content": "pattern_id,hook_family,template\nK1,直述描述,{product}与{point}\n",
        },
    )
    generate = f"{path}/generate"
    batch = post(c, owner, generate, request(oid))
    count = batch["results"][0]["added"]
    assert count >= 2
    rows = get(c, owner, path)["candidates"]
    assert any(r["generation"]["template_id"] == "K1" for r in rows)
    item = rows[0]
    route = f"{path}/candidates"
    pick = {"action": "select", "previous_selected_id": None, "confirmed_product_id": "lamp"}
    post(c, owner, f"{route}/{item['id']}/decision", pick)
    post(c, owner, f"{route}/{item['id']}/decision", {**pick, "previous_selected_id": item["id"]})
    with workspace[-1]() as db:
        assert title_production.uses(db, UUID(pid))[normalize(item["title"])] == 1
    fields = {"output_version_id": oid, "title": "My evening reading lamp", "hashtags": TAGS}
    manual = post(c, owner, route, fields)
    assert manual["hook_family"] == "自述故事"
    for risky, tags in [
        ("治愈失眠", TAGS),
        ("Desk", ["#cup", "#home", "#tea"]),
        ("Just restocked", TAGS),
    ]:
        risk = post(c, owner, route, {**fields, "title": risky, "hashtags": tags})
        assert risk["blockers"]
        post(
            c,
            owner,
            f"{route}/{risk['id']}/decision",
            {**pick, "previous_selected_id": item["id"]},
            422,
        )
    regen = post(c, owner, generate, request(oid, mode="regenerate"))["results"][0]
    assert regen["added"] and regen["archived"] <= regen["added"]
    updated = {r["id"]: r for r in get(c, owner, path)["candidates"]}
    assert updated[item["id"]]["status"] == "selected"
    assert updated[manual["id"]]["status"] == "active"
    rewrite = post(
        c,
        owner,
        route,
        {
            **fields,
            "title": "My travel lamp",
            "previous_id": item["id"],
            "was_selected": True,
            "hook_family": "人群场景",
        },
    )
    assert rewrite["previous_id"] == item["id"] and rewrite["generation"] == item["generation"]
    assert rewrite["version"] == 2 and rewrite["status"] == "active"
    assert rewrite["hook_family"] == "人群场景"
    post(c, owner, f"{route}/{rewrite['id']}/decision", pick)
    result = c.get(f"{path}/export?output_version_id={oid}", headers=owner)
    exported = list(csv.DictReader(StringIO(result.content.decode("utf-8-sig"))))
    assert rewrite["title"] in {r["title"] for r in exported}
    assert all(len(r) == 7 and r["title"] != item["title"] for r in exported)


# Separate locked storyboards ensure the five renders actually have different content.
SCENES = [
    ("学生在书桌前看书", "桌面太挤", "折叠灯臂", "按下开关"),
    ("上班族在办公室学习", "光线不足", "调光", "把台灯装进背包"),
    ("家长在卧室夜读", "床头没地方放", "磨砂", "打开台灯"),
    ("通勤族在咖啡馆阅读", "空间不够", "圆形", "收起灯臂"),
    ("读书人在户外露营", "携带不便", "木质", "放入旅行包"),
]


def test_batch_generation_distinct_final_storyboards(workspace, story, draft, tmp_path):
    c, owner, _, _, pid, session = workspace
    path = f"projects/{pid}/titles"
    start, settings, _, provider, run = story
    prompt, _ = provider.return_value
    outputs = []
    for scene, pain, detail, action in SCENES:
        prompt["shots"][0].update(visual=f"{detail}。{action}", subtitle=scene, voiceover=pain)
        settings["brief"]["audience"] = scene.split("在")[0]
        job = post(c, owner, start, {**settings, "request_key": str(uuid4())}, 202)
        version = run(job["id"])
        reconcile(c, owner, version["charge_id"], 4)
        script = f"storyboards/{version['id']}"
        confirm(c, owner, script, version["latest"])
        render = post(c, owner, f"{script}/renders", request_for(version["latest"]), 202)
        with session() as db:
            renders.execute(db, LocalStorage(tmp_path / "files"), UUID(render["id"]))
        result = get(c, owner, f"{script}/renders")["runs"][0]
        post(c, owner, f"renders/{render['id']}/review", event(result, "approved"))
        outputs.append(result["output_version_id"])
    assert len(set(outputs)) == 5
    req = request(*outputs)
    info = post(c, owner, f"{path}/generate", req)
    page = get(c, owner, path)
    assert len(info["results"]) == 5 and all(r["added"] > 0 for r in info["results"])
    rows = page["candidates"]
    assert sum(r["added"] for r in info["results"]) == len(rows)
    assert len(rows) == len({normalize(row["title"]) for row in rows})
    assert all(len(set(row["hashtags"])) in range(3, 9) and not row["blockers"] for row in rows)
    for oid in outputs:
        current = [row for row in rows if row["output_version_id"] == oid]
        assert len(current) == 5
        assert len({r["hook_family"] for r in current}) >= 3
        assert len({r["generation"]["point"]["text"] for r in current}) == 5
        assert {r["generation"]["rank"] for r in current} == {1, 2, 3, 4, 5}
    assert post(c, owner, f"{path}/generate", req)["replayed"]
    assert get(c, owner, path)["stats"]["pairs"] == len(rows)
    # A type-specific regeneration may offer fewer replacements than requested.
    changed = post(
        c, owner, f"{path}/generate", request(*outputs, mode="regenerate", family="体验赞叹")
    )
    assert any(r["added"] for r in changed["results"])
    latest = get(c, owner, path)["candidates"]
    for result in changed["results"]:
        live = [
            r
            for r in latest
            if r["output_version_id"] == result["output_version_id"] and r["status"] == "active"
        ]
        assert len(live) == len({r["generation"]["point"]["text"] for r in live}) == 5
        assert all(
            r["hook_family"] == "体验赞叹" for r in live if r["batch_id"] == changed["batch_id"]
        )


def test_a_aligns_by_slot_and_only_attaches_supported_project_claims(workspace, first):
    c, owner, _, _, pid, session = workspace
    post(c, owner, url(first), approval(first))
    post(c, owner, url(first, "select"), selection(first))
    with session() as db, db.begin():
        project = db.get_one(Project, UUID(pid))
        project.claims = ["折叠收纳", "便携", "未出镜卖点"]
        run = db.get_one(TrackARun, UUID(first["run_id"]))
        mix = db.get_one(TrackAMix, UUID(first["id"]))
        line = run.segments[0]
        run.segments = [
            {**line, "slot": mix.shots[0]["slot"], "text": "折叠收纳", "visual": "不便携"}
        ]
        mix.shots = [{**mix.shots[0], "slot": 55}, mix.shots[0]]
    path = f"projects/{pid}/titles"
    post(c, owner, path + "/generate", request(first["output_version_id"]))
    (out,) = get(c, owner, path)["outputs"]
    assert any("无对应拆解" in line for line in out["evidence"])
    claims = [p for p in out["points"] if "匹配的项目卖点" in p["source"]]
    assert [p["text"] for p in claims] == ["折叠收纳"]
    assert all(p["slot"] == first["shots"][0]["slot"] for p in out["points"])


def test_b_split_shots_are_read_from_final_cut(workspace, locked):
    c, owner, _, _, pid, session = workspace
    oid = render_b(c, owner, locked)
    with session() as db, db.begin():
        render = db.scalar(select(RenderRun).filter_by(output_version_id=UUID(oid)))
        shots = render.inputs["shots"]
        extra = {**shots[0], "voiceover": "背包装进储物柜", "subtitle": "拆分后的字幕"}
        render.inputs = {**render.inputs, "shots": [*shots, extra]}
    path = f"projects/{pid}/titles"
    post(c, owner, path + "/generate", request(oid))
    (out,) = get(c, owner, path)["outputs"]
    assert "拆分后的字幕" in " ".join(out["evidence"])
    assert "背包装进储物柜" in " ".join(out["evidence"])
