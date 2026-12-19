"""Conversation history, explicit approvals, and binding to the existing run state machine."""

from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app import orchestrator
from app.agent_memory import AgentInput, Key, Title, command, lock_project, memory_query, router
from app.auth import DB, Access
from app.harness import agent_brain, model_router
from app.harness import agent_chat as chat
from app.harness.orchestration_inputs import Create
from app.harness.orchestrator import apply
from app.models import OrchestratorMessage as Message
from app.models import OrchestratorSession as ChatSession
from app.models import ProjectMemory, now
from app.publish_schema import Instant


class BrainStatus(BaseModel):
    local: bool = True
    swanyo: bool
    model: str | None
    reserve_cents: int | None
    quote_id: str | None
    active_sessions: int
    active_memories: int
    proposed_memories: int


class NewSession(AgentInput):
    request_id: Key
    title: Title = "新对话"
    brain_mode: chat.Brain = "local"


class SessionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    brain_mode: chat.Brain
    active_run_id: UUID | None
    status: str
    created_at: Instant
    updated_at: Instant


class MessageView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    seq: int
    role: str
    content: str
    brain_used: str
    tool_trace_json: list[dict]
    action_cards_json: list[dict]
    linked_run_id: UUID | None
    cost_cents: int | None
    created_at: Instant


class Conversation(SessionView):
    context_memory_titles: list[str]
    rolling_summary: str
    messages: list[MessageView]
    active_run: orchestrator.RunDetail | None


class ConfirmDraft(AgentInput):
    request_id: Key
    message_id: UUID
    card_index: int = Field(default=0, ge=0, le=3, strict=True)


@router.get("/status")
def status(db: DB, member: Access) -> BrainStatus:
    config = model_router.swanyo_settings()
    pid = member.project_id

    def count(table, state):
        return db.scalar(
            select(func.count()).select_from(table).filter_by(project_id=pid, status=state)
        )

    return BrainStatus(
        swanyo=bool(config),
        model=config.name if config else None,
        reserve_cents=config.reserve_cents if config else None,
        quote_id=agent_brain.quote(config) if config else None,
        active_sessions=count(ChatSession, "active"),
        active_memories=count(ProjectMemory, "active"),
        proposed_memories=count(ProjectMemory, "proposed"),
    )


def lookup(db, member, sid):
    row = db.scalar(select(ChatSession).filter_by(project_id=member.project_id, id=sid))
    if not row:
        raise HTTPException(404, "找不到此项目的会话。")
    return row


@router.get("/sessions")
def sessions(db: DB, member: Access) -> list[SessionView]:
    return list(
        db.scalars(
            select(ChatSession)
            .filter_by(project_id=member.project_id)
            .order_by(ChatSession.updated_at.desc(), ChatSession.id)
        )
    )


@router.post("/sessions", status_code=201)
def new_session(data: NewSession, db: DB, member: Access) -> SessionView:
    prior, record = command(db, member, "created", data)
    if prior:
        return lookup(db, member, UUID(prior["session_id"]))
    if data.brain_mode == "swanyo" and not model_router.swanyo_settings():
        raise HTTPException(503, "Swanyo 规划大脑暂未配置。")
    row = ChatSession(
        id=uuid4(),
        project_id=member.project_id,
        created_by=member.user_id,
        title=data.title,
        brain_mode=data.brain_mode,
    )
    db.add(row)
    record(session_id=str(row.id))
    return row


def messages(db, session):
    return select(Message).filter_by(session_id=session.id, project_id=session.project_id)


@router.get("/sessions/{session_id}")
def detail(session_id: UUID, db: DB, member: Access) -> Conversation:
    s = lookup(db, member, session_id)
    return Conversation(
        **SessionView.model_validate(s).model_dump(),
        context_memory_titles=[
            m.title for m in db.scalars(memory_query(member.project_id, "active").limit(12))
        ],
        rolling_summary=s.rolling_summary,
        messages=list(db.scalars(messages(db, s).order_by(Message.seq))),
        active_run=orchestrator.detail(s.active_run_id, db, member) if s.active_run_id else None,
    )


def cards(db, member, s, reply, answer, refs, trace):
    result = []
    for proposal in answer.action_cards:
        card = proposal.model_dump()
        if proposal.type == "create_run_draft":
            if any(c["type"] == "create_run_draft" for c in result):
                continue
            if refs.asset_version_id and proposal.track == "b":
                reply.content = "B 线需要参考视频。请改选参考条目或取消附带可剪辑素材后重试。"
                continue
            item = refs.research_item_id
            if not item and proposal.track == "b":
                chat.call_tools(
                    db,
                    member,
                    {},
                    [chat.ToolCall(name="list_viral_pool", query="", category=None)],
                    trace,
                )
                pool = next(t["result"]["items"] for t in trace if t["name"] == "list_viral_pool")
                item = pool[0]["id"] if pool else None
            card.update(
                content=proposal.content[:1500],
                research_item_id=str(item) if item else None,
                asset_version_id=str(refs.asset_version_id) if refs.asset_version_id else None,
            )
        if proposal.type == "open_gate":
            target = chat.gate_target(db, member.project_id, s.active_run_id)
            if not target:
                continue
            card.update(run_id=str(target.id), gate=target.current_gate)
        if proposal.type == "propose_memory":
            memory = ProjectMemory(
                id=uuid4(),
                project_id=member.project_id,
                created_by=member.user_id,
                title=proposal.title,
                content=proposal.content,
                category=proposal.category,
                source="agent_proposed",
                status="proposed",
                source_session_id=s.id,
                source_message_id=reply.id,
            )
            db.add(memory)
            card.update(memory_id=str(memory.id))
        result.append(card)
    return result


def close_interrupted(db, s, last):
    # Only needed after a process exit between a durable paid dispatch and its reply.
    if last and last.role == "user":
        if chat.utc(last.created_at) + timedelta(minutes=6) > now():
            raise HTTPException(409, "上一条消息仍在处理。请稍后刷新。")
        db.add(
            Message(
                session_id=s.id,
                project_id=s.project_id,
                role="system_event",
                seq=last.seq + 1,
                content="上一轮中断。请核对费用台账。系统不会重发。",
                brain_used=last.brain_used,
            )
        )
        db.flush()
        return last.seq + 1
    return last.seq if last else 0


@router.post("/sessions/{session_id}/messages")
def send(session_id: UUID, data: chat.SendMessage, db: DB, member: Access) -> Conversation:
    prior, record = command(db, member, "sent", data, session_id)
    session = lookup(db, member, session_id)
    if prior:
        return detail(session_id, db, member)
    if session.status != "active":
        raise HTTPException(409, "会话已归档。")
    last = db.scalar(messages(db, session).order_by(Message.seq.desc()).limit(1))
    seq = close_interrupted(db, session, last) + 1
    brain = data.brain_mode or session.brain_mode
    user = Message(
        id=uuid4(),
        session_id=session.id,
        project_id=member.project_id,
        role="user",
        content=data.content,
        seq=seq,
        request_key=data.request_id,
        brain_used=brain,
    )
    session.brain_mode = brain
    session.updated_at = now()
    if seq == 1 and session.title == "新对话":
        session.title = " ".join(data.content.split())[:36]
    db.add(user)
    record(message_id=str(user.id), brain=brain)
    chat.compact(db, session, seq)
    ctx = chat.context(db, member, session, data.context_refs)
    trace = []
    failure = None
    amount = 0
    if brain == "local":
        answer = chat.local(db, member, session, ctx, data.content, trace)
    else:
        config = agent_brain.preflight(data, ctx)
        answer, amount, failure = agent_brain.respond(db, member, user.id, ctx, data, trace, config)
        lock_project(db, member)
    reply = Message(
        id=uuid4(),
        session_id=session.id,
        project_id=member.project_id,
        role="system_event" if failure else "assistant",
        content=failure or answer.reply,
        seq=seq + 1,
        brain_used=brain,
        cost_cents=amount,
    )
    reply.action_cards_json = (
        cards(db, member, session, reply, answer, data.context_refs, trace) if answer else []
    )
    reply.tool_trace_json = trace
    session.updated_at = now()
    db.add(reply)
    db.flush()
    chat.compact(db, session, seq + 1)
    if failure:
        db.commit()
        raise HTTPException(502, failure)
    return detail(session_id, db, member)


@router.post("/sessions/{session_id}/actions/create-run", status_code=201)
def create_run(
    session_id: UUID, data: ConfirmDraft, svc: orchestrator.RuntimeServices
) -> orchestrator.RunDetail:
    db, member = svc.db, svc.member
    prior, record = command(db, member, "run_confirmed", data, session_id)
    session = lookup(db, member, session_id)
    if prior:
        return orchestrator.detail(UUID(prior["run_id"]), db, member)
    msg = db.scalar(messages(db, session).filter_by(id=data.message_id, role="assistant"))
    if not msg or data.card_index >= len(msg.action_cards_json):
        raise HTTPException(404, "未找到该会话的动作卡。")
    card = msg.action_cards_json[data.card_index]
    if card["type"] != "create_run_draft" or session.status != "active":
        raise HTTPException(409, "请选择有效的建单草案。")
    last = db.scalar(messages(db, session).order_by(Message.seq.desc()).limit(1))
    if last.role == "user":
        raise HTTPException(409, "请等待当前对话完成后再确认。")
    if msg.linked_run_id:
        rid = msg.linked_run_id
    else:
        # Advance only the read-only trend step, never a paid or media operation.
        draft = Create(
            request_id=f"chat:{msg.id}",
            track=card["track"],
            goal=card["content"],
            auto_advance=card["track"] == "b",
            research_item_id=card["research_item_id"],
            asset_version_id=card["asset_version_id"],
        )
        rid = apply(svc, "create", draft)
        msg.linked_run_id = session.active_run_id = rid
        session.updated_at = now()
        db.add(
            Message(
                project_id=member.project_id,
                session_id=session.id,
                seq=db.scalar(select(func.max(Message.seq)).filter_by(session_id=session.id)) + 1,
                role="system_event",
                content="已确认建单。当前门禁请在运行控制台处理。",
                linked_run_id=rid,
            )
        )
    record(run_id=str(rid), message_id=str(msg.id))
    return orchestrator.detail(rid, db, member)
