"""Read the same project records as the fixed production routes. No live services."""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.exc import NoResultFound
from test_publishing import analysis as analysis
from test_publishing import approval, approved, post, request, selection, url
from test_publishing import draft as draft
from test_publishing import first as first
from test_publishing import locked as locked
from test_publishing import plan as plan
from test_publishing import routed as routed
from test_publishing import selected_b as selected_b
from test_publishing import setup_story as setup_story
from test_publishing import story as story
from test_publishing import track as track
from test_publishing import upload as upload

from app.harness.context_builder import build_project_context
from app.models import Asset, Project


def test_context_is_read_only_nested_and_isolated(workspace):
    client, owner, _, _, pid, session = workspace
    pack = {
        "locale": "es",
        "brief": {"summary": "Example"},
        "banned_words": ["first", "second"],
        "extensions": {"roles": ["setup"], "category_codes": ["DEMO"]},
        "governance": {"review": True},
    }
    body = dict(
        name="Synthetic", product="custom", pack_config=pack, claims=["fact"], forbidden=["first"]
    )
    other = UUID(post(client, owner, "projects", body, 201)["id"])
    with session() as db:
        uid = db.get_one(Project, other).owner_id
        for project_id, scope in (
            (UUID(pid), "internal_original"),
            (other, "internal_original"),
            (other, "licensed_editable"),
            (other, "reference_only"),
            (other, "reference_only"),
        ):
            db.add(Asset(creator_id=uid, project_id=project_id, scope=scope, name="sample.mp4"))
        db.flush()
        seen = []

        def record(conn, cursor, statement, *args):
            seen.append(statement.upper())

        connection = db.connection()
        event.listen(connection, "before_cursor_execute", record)
        try:
            ctx = build_project_context(db, other)
            empty = build_project_context(db, UUID(pid))
            with pytest.raises(NoResultFound):
                build_project_context(db, uuid4())
        finally:
            event.remove(connection, "before_cursor_execute", record)
        assert seen and all(s.startswith("SELECT") and "FOR UPDATE" not in s for s in seen)
        assert not db.new and not db.dirty and not db.deleted
        assert ctx.name == "Synthetic" and ctx.claims == ("fact",)
        assert ctx.banned_words == ("first", "second")
        assert ctx.assets_by_scope == {
            "reference_only": 2,
            "internal_original": 1,
            "licensed_editable": 1,
        }
        assert ctx.editable_assets == 2
        assert empty.editable_assets == 1 and not empty.assets_by_scope["reference_only"]
        assert empty.pack_config != ctx.pack_config
        with pytest.raises(TypeError):
            ctx.pack_config["extensions"]["roles"][0] = "changed"
        with pytest.raises(TypeError):
            ctx.track_a["mixes"]["queued"] = 99
        exported = ctx.model_dump(mode="json")
        assert exported["pack_config"] == pack and exported["project_id"] == str(other)
        exported["pack_config"]["extensions"]["roles"].clear()
        assert db.get_one(Project, other).pack_config == pack
        assert json.loads(ctx.model_dump_json())["pack_config"] == pack


def test_context_latest_preflight_retains_selected_mix(workspace, first, track):
    client, owner, _, _, pid, session = workspace
    post(client, owner, url(first), approval(first))
    post(client, owner, url(first, "select"), selection(first))
    with session() as db:
        ctx = build_project_context(db, UUID(pid))
        assert ctx.track_a == {"preflights": {"A": 1}, "mixes": {"approved": 1}, "selected": 1}
    check, data = track
    post(
        client,
        owner,
        check,
        {**data, "request_key": str(uuid4()), "previous_run_id": first["run_id"]},
    )
    with session() as db:
        ctx = build_project_context(db, UUID(pid))
        assert ctx.track_a["preflights"] == {"awaiting_route": 1}
        assert ctx.track_a["selected"] == 1


def test_context_b_and_g3_summaries_are_scoped(workspace, selected_b):
    client, owner, _, _, pid, session = workspace
    base, candidate, _ = selected_b
    plan = approved(client, owner, base, candidate)
    post(client, owner, base + "/exports", request(plan_ids=[plan["id"]]), 201)
    other = post(client, owner, "projects", {"name": "Other", "product": "custom"}, 201)
    with session() as db:
        ctx = build_project_context(db, UUID(pid))
        assert ctx.track_b["analysis"]["confirmed"] == 1
        assert ctx.track_b["storyboards"]["confirmed"] == 1
        assert ctx.track_b["renders"] == {"approved": 1}
        assert ctx.track_b["selected"] == 1
        assert ctx.publishing == {"plans": {"confirmed": 1}, "attempts": {"exported": 1}}
        assert plan["account"] not in ctx.model_dump_json()
        isolated = build_project_context(db, UUID(other["id"]))
        assert isolated.track_b == {"analysis": {}, "storyboards": {}, "renders": {}, "selected": 0}
        assert isolated.publishing == {"plans": {}, "attempts": {}}
