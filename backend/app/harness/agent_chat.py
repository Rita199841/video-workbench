"""Read-only project tools, bounded prompt composition and typed proposals."""

import re
from datetime import UTC
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Response
from pydantic import ConfigDict, Field, StrictBool, field_validator
from sqlalchemy import func, select

from app import assets, projects, publish_schedule
from app.agent_memory import AgentInput, Category, Content, Key, Title, memory_query, safe_text
from app.harness.context_builder import build_project_context
from app.models import Asset, AssetVersion, OrchestratorMessage, OrchestratorRun, ResearchItem

Brain = Literal["local", "swanyo"]
Tool = Literal[
    "get_project_overview",
    "list_editable_assets",
    "list_viral_pool",
    "list_active_runs",
    "get_schedule_summary",
    "search_project_memories",
]


class Refs(AgentInput):
    research_item_id: UUID | None = None
    asset_version_id: UUID | None = None


class SendMessage(AgentInput):
    request_id: Key
    content: Content
    brain_mode: Brain | None = None
    context_refs: Refs = Field(default_factory=Refs)
    authorize_paid: StrictBool = False
    max_tool_rounds: int = Field(0, strict=True, ge=0, le=2)
    quote_id: str | None = Field(None, max_length=64)


class ToolCall(AgentInput):
    name: Tool
    query: str = Field(max_length=120)
    category: Category | None

    @field_validator("query")
    @classmethod
    def safe_query(cls, query: str) -> str:
        return safe_text(query)


class Proposal(AgentInput):
    type: Literal["create_run_draft", "propose_memory", "open_gate", "open_publish"]
    title: Title
    content: Content
    category: Category
    track: Literal["a", "b", "auto"]


class Answer(AgentInput):
    model_config = ConfigDict(strict=True)
    reply: Content
    tool_calls: list[ToolCall] = Field(max_length=6)
    action_cards: list[Proposal] = Field(max_length=4)


def runs(db, pid, *, active=False, limit=5):
    stmt = select(OrchestratorRun).filter_by(project_id=pid)
    if active:
        stmt = stmt.where(OrchestratorRun.status.in_(("planned", "running", "waiting_gate")))
    return [
        dict(
            id=str(r.id),
            goal=r.goal[:180],
            status=r.status,
            gate=r.current_gate,
            track=r.context_json.get("track"),
        )
        for r in db.scalars(
            stmt.order_by(OrchestratorRun.updated_at.desc(), OrchestratorRun.id).limit(limit)
        )
    ]


def utc(t):
    return t.astimezone(UTC) if t.tzinfo else t.replace(tzinfo=UTC)


def transcript(db, session):
    recent = list(
        db.scalars(
            select(OrchestratorMessage)
            .filter_by(session_id=session.id, project_id=session.project_id)
            .order_by(OrchestratorMessage.seq.desc())
            .limit(16)
        )
    )
    return [
        {"role": m.role, "content": m.content if m is recent[0] else m.content[:480]}
        for m in reversed(recent)
    ]


def compact(db, session, seq):
    if seq <= 24:
        return
    # Preserve the full transcript in storage. Summarize each evicted turn exactly once.
    stmt = select(OrchestratorMessage).filter_by(
        session_id=session.id, project_id=session.project_id
    )
    end = seq - 16
    if session.rolling_summary:
        previous = int(session.rolling_summary.splitlines()[-1].split()[0])
        stmt = stmt.where(OrchestratorMessage.seq > previous)
    old = db.scalars(stmt.where(OrchestratorMessage.seq <= end).order_by(OrchestratorMessage.seq))
    lines = [session.rolling_summary] if session.rolling_summary else []
    for m in old:
        lines.append(f"{m.seq} {m.role} · {' '.join(m.content.split())[:128]}")
    session.rolling_summary = "\n".join(lines)[-2400:]


def material(db, pid, refs):
    selected = {}
    if refs.research_item_id:
        item = db.scalar(select(ResearchItem).filter_by(project_id=pid, id=refs.research_item_id))
        if not item:
            raise HTTPException(404, "参考条目不存在。")
        selected["research"] = {"id": str(item.id), "source": item.source_type}
    if refs.asset_version_id:
        row = db.execute(
            select(Asset, AssetVersion)
            .join(AssetVersion)
            .where(Asset.project_id == pid, AssetVersion.id == refs.asset_version_id)
        ).first()
        if not row:
            raise HTTPException(404, "素材版本不存在。")
        if row.Asset.scope == "reference_only":
            raise HTTPException(422, "参考视频请从参考池选择。不能作为可剪辑素材。")
        selected["asset"] = {"id": str(row.AssetVersion.id), "name": row.Asset.name[:120]}
    return selected


def gate_counts(db, pid):
    return dict(
        db.execute(
            select(OrchestratorRun.current_gate, func.count())
            .filter_by(project_id=pid, status="waiting_gate")
            .where(OrchestratorRun.current_gate.is_not(None))
            .group_by(OrchestratorRun.current_gate)
        ).all()
    )


def context(db, member, session, refs):
    pid = member.project_id
    project = build_project_context(db, pid).model_dump(mode="json")
    pack = project.pop("pack_config")
    memories = db.scalars(memory_query(pid, "active").limit(12))
    return {
        "L0": {k: project[k] for k in ("product", "claims", "banned_words")}
        | {"locale": pack.get("locale"), "tone": pack.get("tone")},
        "L3": [
            dict(category=m.category, title=m.title, content=m.content[:650], pinned=m.pinned)
            for m in memories
        ],
        "L2": {
            "project": {
                k: project[k]
                for k in (
                    "name",
                    "assets_by_scope",
                    "editable_assets",
                    "track_a",
                    "track_b",
                    "publishing",
                )
            },
            "runs": runs(db, pid),
            "gates": gate_counts(db, pid),
            "attached": material(db, pid, refs),
        },
        "L1": {"summary": session.rolling_summary, "recent": transcript(db, session)},
    }


def viral_pool(db, pid):
    stmt = (
        select(ResearchItem)
        .filter_by(project_id=pid, source_type="viral_pool")
        .order_by(ResearchItem.created_at.desc(), ResearchItem.id)
    )
    return [
        dict(id=str(r.id), added=utc(r.created_at).isoformat(), has_video=bool(r.asset_version_id))
        for r in db.scalars(stmt.limit(10))
    ]


def execute_tool(db, member, ctx, call):
    pid = member.project_id
    name = call.name
    if name == "get_project_overview":
        return {
            **ctx["L2"]["project"],
            "available_cents": projects.read_summary(db, member).available_cents,
        }
    if name == "list_editable_assets":
        stmt = (
            select(Asset, AssetVersion)
            .join(AssetVersion)
            .where(
                Asset.project_id == pid, Asset.scope.in_(("licensed_editable", "internal_original"))
            )
            .order_by(AssetVersion.created_at.desc())
        )
        rows = []
        count = ready = 0
        for a, v in db.execute(stmt.execution_options(yield_per=100)):
            count += 1
            try:
                proxy = v.proxy_720 is not None and assets.preview_target(v)[0] != v.storage_key
            except HTTPException:
                proxy = False
            ready += int(proxy)
            if len(rows) < 10:
                rows.append({"name": a.name[:100], "id": str(v.id), "proxy_720": proxy})
        return {"versions": count, "proxy_ready": ready, "items": rows}
    if name == "list_viral_pool":
        return {"items": viral_pool(db, pid)}
    if name == "list_active_runs":
        return {"items": runs(db, pid, active=True, limit=12), "gates": ctx["L2"]["gates"]}
    if name == "get_schedule_summary":
        board = publish_schedule.schedule(db, member, Response(), days=7)
        return {
            "days": [d.model_dump(mode="json") for d in board.days],
            "gaps": sum(d.gap for d in board.days),
            "conflicts": sum(bool(e.conflicts) for e in board.entries),
            "unscheduled": len(board.unscheduled),
        }
    if name == "search_project_memories":
        stmt = memory_query(pid, "active", call.category, call.query)
        return {
            "items": [
                dict(title=m.title, category=m.category, content=m.content[:300], pinned=m.pinned)
                for m in db.scalars(stmt.limit(12))
            ]
        }
    raise ValueError("Unknown tool")


def call_tools(db, member, ctx, calls, trace):
    for call in calls:
        if any(e["call"] == call.model_dump() for e in trace):
            continue
        trace.append(
            {
                "call": call.model_dump(),
                "name": call.name,
                "result": execute_tool(db, member, ctx, call),
            }
        )


def gate_target(db, pid, active_id):
    return db.scalar(
        select(OrchestratorRun)
        .filter_by(project_id=pid, status="waiting_gate")
        .order_by((OrchestratorRun.id == active_id).desc(), OrchestratorRun.updated_at.desc())
        .limit(1)
    )


def describe(record):
    result = record["result"]
    match record["name"]:
        case "get_project_overview":
            return (
                f"「{result['name']}」有 {result['editable_assets']} 份可剪辑素材。"
                f"{result['assets_by_scope']['reference_only']} 份仅供参考。"
                f"A 线已选 {result['track_a']['selected']} 条。"
                f"B 线已选 {result['track_b']['selected']} 条。"
                f"发布计划 {sum(result['publishing']['plans'].values())} 条。"
                f"可用预算 ¥{result['available_cents'] / 100:.2f}。"
            )
        case "list_editable_assets":
            return (
                f"可剪辑素材共 {result['versions']} 个版本。"
                f"其中 {result['proxy_ready']} 个已备好 720p 代理。"
            )
        case "list_viral_pool":
            return (
                f"爆款池最近查到 {len(result['items'])} 条参考。"
                if result["items"]
                else "爆款池暂无条目。请先登记参考。"
            )
        case "list_active_runs":
            labels = "、".join(f"{gate} {n} 条" for gate, n in result["gates"].items())
            return f"等待人工处理的门禁有 {labels}。" if labels else "当前没有待处理门禁。"
        case "get_schedule_summary":
            return (
                f"未来 7 天还缺 {result['gaps']} 条排期。{result['conflicts']} 条存在时间冲突。"
                f"{result['unscheduled']} 条合格成片可排期。"
            )
        case "search_project_memories":
            titles = "、".join(m["title"] for m in result["items"])
            return "生效记忆包括" + titles + "。" if titles else "没有匹配的生效记忆。"


def local(db, member, session, ctx, text, trace):
    q = text.casefold()
    calls = []
    cards = []
    notes = []

    def ask(name, query="", category=None):
        calls.append(ToolCall(name=name, query=query, category=category))

    def add(kind, title, content, category="workflow", track="auto"):
        cards.append(
            Proposal(type=kind, title=title, content=content, category=category, track=track)
        )

    remember = re.search(
        r"记住|以后|下次都|避免|偏好|习惯|remember\b|from now on|always |never |i prefer", q
    )
    if remember and not re.search(
        r"哪些|什么|查看|搜索|列出|有哪些|查询|what |which |show |list |search ", q
    ):
        body = (
            re.sub(r"^(?:请?记住|remember)\s*[:\uff1a,\uff0c]?\s*", "", text, flags=re.I).strip()
            or text
        )
        category = (
            "avoid"
            if re.search("不要|避免|禁止|never|avoid", q)
            else "workflow"
            if re.search("排期|流程|schedule", q)
            else "audience"
            if re.search("受众|人群|audience", q)
            else "preference"
        )
        add("propose_memory", " ".join(body.split())[:52], body, category)
        notes.append("已整理成记忆提议。同项目的新对话会在你采纳后使用这条记忆。")
    else:
        if re.search("项目|全景|概览|现状|预算|project|overview|budget|status", q):
            ask("get_project_overview")
        if re.search("素材|库存|代理|asset|stock|proxy", q):
            ask("list_editable_assets")
        if re.search("爆款|参考池|viral|reference pool", q):
            ask("list_viral_pool")
        if re.search("缺口|空档|排期|发布|手机|schedule|gap|publish|push", q):
            ask("get_schedule_summary")
            add("open_publish", "查看发布中心", "核对排期、G3 与交接记录")
        if re.search("卡住|门禁|运行|编排单|gate|active runs|blocked|pending", q):
            ask("list_active_runs")
            if gate_target(db, member.project_id, session.active_run_id):
                add("open_gate", "处理待确认门禁", "进入运行控制台查看证据")
        if re.search("记忆|偏好|习惯|避坑|memories|memory|preference", q):
            keyword = re.search(
                r"(?:搜索|查找|search)\s*(?:记忆|memories)?\s*[:\uff1a]?\s*(.*)", text, re.I
            )
            categories = {
                "avoid": "避坑|避免|avoid",
                "audience": "人群|受众|audience",
                "workflow": "流程|排期|workflow",
                "retro": "复盘|retro",
                "preference": "偏好|preference",
            }
            category = next((k for k, words in categories.items() if re.search(words, q)), None)
            ask("search_project_memories", keyword[1].strip()[:120] if keyword else "", category)
        if re.search(
            r"建|生成|复刻|混剪|生产|create|make|clone|remix|draft|start", q
        ) and re.search(r"复刻|混剪|任务|编排|爆款|[ab]\s*线|run\b|track|clone|mix|viral", q):
            track = "a" if re.search(r"混剪|a\s*线|track a|mix", q) else "b"
            add("create_run_draft", f"{track.upper()} 线编排草案", text, track=track)
            notes.append("确认草案后将创建编排单。请在运行控制台处理门禁。")
        if not cards and not calls:
            ask("get_project_overview")
            notes.append("可以继续查看素材、参考池、排期或待处理门禁。")
    call_tools(db, member, ctx, calls, trace)
    if ctx["L3"] and any(c.type == "create_run_draft" for c in cards):
        notes.append("本轮参考了 " + str(len(ctx["L3"])) + " 条项目记忆。")
    reply = "\n".join([describe(t) for t in trace] + notes)
    return Answer(reply=reply[:2000], tool_calls=calls, action_cards=cards)
