from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import event, select, update
from test_titles import analysis as analysis
from test_titles import approval, post, render_b, url
from test_titles import draft as draft
from test_titles import first as first
from test_titles import locked as locked
from test_titles import plan as plan
from test_titles import routed as routed
from test_titles import setup_story as setup_story
from test_titles import story as story
from test_titles import track as track
from test_titles import upload as upload

from app.models import CostEntry, Project, RenderReview


def add(db, pid, kind, cents, estimated=False, hour=16):
    project = db.get_one(Project, UUID(pid))
    db.add(
        CostEntry(
            project_id=project.id,
            actor_id=project.owner_id,
            event_key=str(uuid4()),
            tool="synthetic",
            evidence="offline",
            run_kind=kind,
            amount_cents=cents,
            estimated=estimated,
            created_at=datetime(2025, 1, 3, hour, tzinfo=UTC),
        )
    )


def test_costs_access_dates_and_no_locks(workspace):
    c, h, guest, name, pid, session = workspace
    path = f"projects/{pid}/cost-report"
    assert c.get(path).status_code == 401
    assert c.get(path, headers=guest).status_code == 404
    c.put(
        f"projects/{pid}/members", headers=h, json={"username": name, "role": "member"}
    ).raise_for_status()
    other = post(c, h, "projects", {"name": "other", "product": "sample"}, 201)["id"]
    with session() as db, db.begin():
        add(db, other, None, 999)
        add(db, pid, None, 90, hour=15)
        add(db, pid, "analysis", 24)
        add(db, pid, "analysis", None)
        add(db, pid, "storyboard", 30, True)
        add(db, pid, "title_rewrite", None)
        add(db, pid, "planner", 0)
        conn = db.get_bind()
        seen = []

        def watch(conn, cursor, statement, *args):
            seen.append(" ".join(statement.upper().split()))

        db.flush()
        event.listen(conn, "before_cursor_execute", watch)
        try:
            out = c.get(path, headers=guest)
            assert out.status_code == 200, out.text
            assert c.get(f"projects/{pid}/overview", headers=guest).json()["project_id"] == pid
        finally:
            event.remove(conn, "before_cursor_execute", watch)
        assert seen and not any(
            lock in s
            for s in seen
            for lock in ("FOR UPDATE", "FOR NO KEY UPDATE", "FOR SHARE", "FOR KEY SHARE")
        )
    data = out.json()
    assert data["currency"] == "CNY" and data["accepted_deliveries"] == 0
    assert data["cost_per_accepted_cents"] is None and data["refund_offset_cents"] == 0
    assert (data["confirmed_cents"], data["estimated_cents"], data["pending_count"]) == (114, 30, 2)
    assert data["net_cost_cents"] == 144
    groups = data["by_kind"]
    assert groups["manual"]["confirmed_cents"] == 90
    assert groups["analysis"]["pending_count"] == groups["title_rewrite"]["pending_count"] == 1
    assert groups["storyboard"]["estimated_cents"] == 30
    assert groups["planner"]["pending_count"] == 0
    assert c.get(path + "?to_date=2025-01-03", headers=h).json()["total_cost_cents"] == 90
    assert c.get(path + "?from_date=2025-01-04", headers=h).json()["total_cost_cents"] == 54
    assert c.get(path + "?from_date=2025-01-04&to_date=2025-01-03", headers=h).status_code == 422


def test_accepted_a_and_review_period(workspace, first):
    c, h, _, _, pid, session = workspace
    path = f"projects/{pid}/cost-report"
    assert c.get(path, headers=h).json()["track_a"] == 0
    post(c, h, url(first), approval(first))
    with session() as db, db.begin():
        assert db.scalar(select(RenderReview.id).where(RenderReview.action == "approved"))
        db.execute(
            update(RenderReview)
            .where(
                RenderReview.action == "approved",
                RenderReview.output_version_id == UUID(first["output_version_id"]),
            )
            .values(created_at=datetime(2025, 1, 3, 16, tzinfo=UTC))
        )
    data = c.get(path, headers=h).json()
    assert (data["track_a"], data["track_b"], data["accepted_deliveries"]) == (1, 0, 1)
    assert data["cost_per_accepted_cents"] == 0
    assert c.get(path + "?to_date=2025-01-03", headers=h).json()["track_a"] == 0
    assert c.get(path + "?from_date=2025-01-04", headers=h).json()["track_a"] == 1


def test_qualified_b_and_unit_economics(workspace, locked):
    c, h, _, _, pid, session = workspace
    path = f"projects/{pid}/cost-report"
    render_b(c, h, locked)
    render_b(c, h, locked)
    with session() as db, db.begin():
        add(db, pid, "analysis", 100)
        add(db, pid, "planner", 21, True)
        db.execute(
            update(RenderReview)
            .where(RenderReview.action == "approved")
            .values(created_at=datetime(2025, 1, 3, 16, tzinfo=UTC))
        )
    subset = c.get(path + "?from_date=2025-01-04&to_date=2025-01-04", headers=h).json()
    assert subset["track_a"] == 0 and subset["track_b"] == 2
    assert subset["cost_per_accepted_cents"] == 60.5
