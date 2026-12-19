"""Project chat, reviewed memories, and planner receipts without synthetic runs."""

import sqlalchemy as sa
from alembic import op

revision = "0024_agent_chat_memory"
down_revision = "0023_draftpilot_schedule"
branch_labels = None
depends_on = None

SESSIONS = "orchestrator_sessions"
MESSAGES = "orchestrator_messages"
MEMORIES = "project_memories"
PLANNER = "orchestrator_planner_attempts"


def identity():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def shared():
    return (
        *identity(),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade():
    with op.batch_alter_table(PLANNER) as batch:
        batch.alter_column("step_id", existing_type=sa.Uuid(), nullable=True)
        batch.create_check_constraint(
            "ck_planner_origin", "step_id IS NOT NULL OR skill_version = 'agent-chat@1'"
        )
    op.create_table(
        SESSIONS,
        *shared(),
        sa.Column("title", sa.String(), nullable=False, server_default="新对话"),
        sa.Column("brain_mode", sa.String(), nullable=False, server_default="local"),
        sa.Column("status", sa.String(), nullable=False, server_default="active"),
        sa.Column("rolling_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("active_run_id", sa.Uuid(), sa.ForeignKey("orchestrator_runs.id")),
        sa.CheckConstraint("brain_mode IN ('local','swanyo')", name="ck_session_brain"),
        sa.CheckConstraint("status IN ('active','archived')", name="ck_session_status"),
    )
    op.create_table(
        MESSAGES,
        *identity(),
        sa.Column(
            "session_id", sa.Uuid(), sa.ForeignKey("orchestrator_sessions.id"), nullable=False
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("brain_used", sa.String(), nullable=False, server_default="local"),
        sa.Column("tool_trace_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("action_cards_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("linked_run_id", sa.Uuid()),
        sa.Column("cost_cents", sa.Integer()),
        sa.Column("request_key", sa.String()),
        sa.UniqueConstraint("session_id", "seq", name="uq_agent_seq"),
        sa.CheckConstraint("role IN ('user','assistant','system_event')", name="ck_message_role"),
    )
    cond = sa.text("request_key IS NOT NULL")
    op.create_index(
        "uq_agent_request",
        MESSAGES,
        ["session_id", "request_key"],
        unique=True,
        postgresql_where=cond,
        sqlite_where=cond,
    )
    op.create_index("ix_orchestrator_messages_session_id", MESSAGES, ["session_id"])
    op.create_table(
        MEMORIES,
        *shared(),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="active"),
        sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("source_session_id", sa.Uuid(), sa.ForeignKey("orchestrator_sessions.id")),
        sa.Column("source_message_id", sa.Uuid()),
        sa.CheckConstraint(
            "category IN ('preference','avoid','audience','workflow','retro')",
            name="ck_memory_category",
        ),
        sa.CheckConstraint(
            "source IN ('user_manual','agent_proposed','gate_feedback','imported')",
            name="ck_memory_source",
        ),
        sa.CheckConstraint("status IN ('proposed','active','archived')", name="ck_memory_status"),
        sa.CheckConstraint(
            "length(title) BETWEEN 1 AND 120 AND length(content) BETWEEN 1 AND 2000",
            name="ck_memory_length",
        ),
    )
    op.create_index("ix_memory_context", MEMORIES, ["project_id", "status", "pinned", "updated_at"])
    for table in (SESSIONS, MESSAGES, MEMORIES):
        op.create_index(f"ix_{table}_project_id", table, ["project_id"])


def downgrade():
    guard = """EXISTS (SELECT 1 FROM orchestrator_sessions)
    OR EXISTS (SELECT 1 FROM orchestrator_messages)
    OR EXISTS (SELECT 1 FROM project_memories)
    OR EXISTS (SELECT 1 FROM orchestrator_planner_attempts WHERE step_id IS NULL)"""
    if op.get_context().dialect.name == "postgresql":
        op.execute(
            "LOCK TABLE orchestrator_sessions, orchestrator_messages, project_memories, "
            "orchestrator_planner_attempts IN ACCESS EXCLUSIVE MODE"
        )
        op.execute(f"""DO $$ BEGIN IF {guard} THEN RAISE EXCEPTION
            'Agent data exists. Downgrade refused.'; END IF; END $$""")
    elif op.get_bind().scalar(sa.text(f"SELECT {guard}")):
        raise RuntimeError("Agent data exists. Downgrade refused.")
    for table in (MESSAGES, MEMORIES, SESSIONS):
        op.drop_table(table)
    with op.batch_alter_table(PLANNER) as batch:
        batch.drop_constraint("ck_planner_origin", type_="check")
        batch.alter_column("step_id", existing_type=sa.Uuid(), nullable=False)
