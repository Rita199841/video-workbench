"""Custom projects, source identity, durable routing and read-only run inspection."""

from uuid import UUID, uuid4

from test_research import upload as upload
from test_track_a_flow import track as track

from app.harness.story_schema import Brief
from app.models import OrchestratorRun, OrchestratorStep, Project


def test_custom_project_and_partial_pack_permissions(workspace):
    c, owner, guest, username, _, session = workspace
    pack = {
        "locale": "fr-CA",
        "tone": "轻松",
        "brief": {"audience": ["远足者"]},
        "governance": {"review": True},
        "banned_words": ["绝对防水"],
        "extensions": {"campaign": 2},
    }
    created = c.post(
        "projects",
        headers=owner,
        json={
            "name": "户外",
            "product": "  轻量登山背包  ",
            "forbidden": ["零负担"],
            "pack_config": pack,
        },
    )
    assert created.status_code == 201, created.text
    project = created.json()
    assert project["product"] == "轻量登山背包" and project["pack_config"] == pack
    path = f"projects/{project['id']}"
    changes = {"name": "远足", "claims": ["双肩"], "pack_config": {"tone": "简约"}}
    assert c.patch(path, headers=guest, json=changes).status_code == 404
    for role, code in (("member", 403), ("editor", 200)):
        data = {"username": username, "role": role}
        assert c.put(path + "/members", headers=owner, json=data).status_code == 204
        assert c.patch(path, headers=guest, json=changes).status_code == code
    for bad in (
        {},
        {"product": " "},
        {"limit_cents": 1},
        {"budget": 20},
        {"pack_config": None},
        {"pack_config": {"limit_cents": 12}},
        {"pack_config": {"banned_words": [" "]}},
        {"pack_config": {"brief": "x" * 33000}},
        {"pack_config": {"governance": []}},
    ):
        assert c.patch(path, headers=owner, json=bad).status_code == 422
    response = c.patch(path, headers=owner, json={"product": "徒步包"})
    assert response.status_code == 200
    saved = c.get(path, headers=owner).json()
    assert saved["name"] == "远足" and saved["claims"] == ["双肩"]
    assert saved["product"] == "徒步包" and saved["pack_config"] == {**pack, "tone": "简约"}
    brief = Brief(
        product=saved["product"],
        claims=saved["claims"],
        forbidden=saved["forbidden"],
        audience="远足者",
        language="fr-CA",
        duration_sec=12,
        aspect_ratio="9:16",
        content_format="demo",
    )
    assert brief.product == "徒步包"
    cleared = c.patch(path, headers=owner, json={"pack_config": {"tone": ""}}).json()
    assert "tone" not in cleared["pack_config"] and cleared["pack_config"]["locale"] == "fr-CA"
    with session() as db:
        assert db.get_one(Project, UUID(project["id"])).banned_words == ["零负担", "绝对防水"]


def test_entry_type_dedup_keeps_original_origin_and_distinct_videos(workspace, upload):
    c, owner, _, _, pid, _ = workspace
    path = f"projects/{pid}/research-items"
    first = "https://EXAMPLE.invalid:443/watch?b=2&utm_source=test&a=1#clip"
    clean = "https://example.invalid/watch?a=1&b=2"
    pool = {"source_url": first, "source_type": "viral_pool"}
    row = c.post(path, headers=owner, json=pool).json()
    assert row["source_type"] == "viral_pool" and len(row["source_key"]) == 64
    manual = {"source_url": clean}
    assert c.post(path, headers=owner, json=manual).json() == row
    invalid = {**manual, "source_type": "scrape"}
    assert c.post(path, headers=owner, json=invalid).status_code == 422
    one = upload(url=clean)
    two = upload("red", url=clean)
    items = c.get(path, headers=owner).json()
    assert len(items) == 2
    assert {r["asset_version_id"] for r in items} == {one["version_id"], two["version_id"]}
    original = next(r for r in items if r["id"] == row["id"])
    assert original["source_type"] == "viral_pool"
    assert original["asset_version_id"] == one["version_id"]
    different = c.post(path, headers=owner, json={"source_url": clean + "3"}).json()
    assert different["source_type"] == "manual_url" and different["source_key"] != row["source_key"]
    other = c.post("projects", headers=owner, json={"product": "茶叶", "name": "二"}).json()
    assert other["pack_config"] == {}
    path = f"projects/{other['id']}/research-items"
    assert c.post(path, headers=owner, json=manual).json()["id"] != row["id"]


def test_handoff_survives_new_request_but_not_superseding_preflight(workspace, track):
    c, owner, guest, *_ = workspace
    path, data = track
    run = c.post(path, headers=owner, json=data).json()
    assert c.get(path + "/handoff", headers=owner).json() is None
    route = f"{path}/{run['id']}/route"
    routed = c.post(route, headers=owner, json={"route": "B"}).json()
    assert routed["route"] == "B"
    assert c.get(path + "/handoff", headers=guest).status_code == 404
    assert c.get(path + "/handoff", headers=owner).json() == routed
    new = {**data, "previous_run_id": run["id"], "request_key": str(uuid4())}
    assert c.post(path, headers=owner, json=new).status_code == 200
    assert c.get(path + "/handoff", headers=owner).json() is None


def test_orchestrator_project_scoped_query_compatibility(workspace):
    c, owner, guest, _, pid, session = workspace
    path = f"projects/{pid}/orchestrator/runs"
    assert c.get(path, headers=owner).json() == []
    assert c.post(path, headers=owner, json={}).status_code == 422
    with session() as db, db.begin():
        project = db.get_one(Project, UUID(pid))
        run = OrchestratorRun(
            project_id=project.id,
            created_by=project.owner_id,
            goal="样例",
            status="planned",
            current_gate="G1",
            pack_snapshot={"locale": "de"},
            context_json={"source": "synthetic"},
        )
        db.add(run)
        db.flush()
        rid = str(run.id)
        for kind, cost in (("skill", 0), ("api", None)):
            db.add(
                OrchestratorStep(
                    run_id=run.id,
                    step_key=kind,
                    executor_type=kind,
                    executor_name="sample",
                    status="pending",
                    input_ref="source",
                    cost_cents=cost,
                )
            )
    assert c.get(path, headers=guest).status_code == 404
    (summary,) = c.get(path, headers=owner).json()
    assert summary["id"] == rid and "context_json" not in summary
    detail = c.get(f"{path}/{rid}", headers=owner).json()
    assert detail["pack_snapshot"] == {"locale": "de"}
    assert detail["context_json"] == {"source": "synthetic"}
    assert {s["executor_type"]: s["cost_cents"] for s in detail["steps"]} == {
        "skill": 0,
        "api": None,
    }
    other = c.post("projects", headers=owner, json={"product": "木材", "name": "二"}).json()
    url = f"projects/{other['id']}/orchestrator/runs/{rid}"
    assert c.get(url, headers=owner).status_code == 404
