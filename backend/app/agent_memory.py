"""Project memory mutations are explicit. Only approved rows enter prompts."""

import hashlib
import json
import re
import unicodedata
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)
from sqlalchemy import select, update

from app.auth import DB, Access, log_event, require_editor
from app.models import AuditEvent, Project, ProjectMemory, now
from app.publish_schema import Instant

Category = Literal["preference", "avoid", "audience", "workflow", "retro"]
MemoryState = Literal["active", "proposed", "archived"]
Key = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")]
SECRET = re.compile(
    r"(?i)(?:sk-[\w-]{8,}|gh[pousr]_\w{12,}|github_pat_\w+|bearer\s+\S+|-----BEGIN .*PRIVATE KEY"
    r"|(?:api[-_ ]?key|access[-_ ]?token|password|authorization|secret|token|密钥|密码)"
    r"""["']?\s*[:=\uff1a]\s*\S+|://[^/\s]+:[^/\s]+@)"""
)


def safe_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    if SECRET.search(normalized) or any(
        c not in "\n\r\t" and unicodedata.category(c) in {"Cc", "Cs", "Cf"} for c in normalized
    ):
        raise ValueError("请移除密钥、凭据或控制字符。")
    return value


def clean(value: str) -> str:
    if not safe_text(value).strip():
        raise ValueError("内容不能为空。")
    return value.strip()


Title = Annotated[
    str,
    StringConstraints(min_length=1, max_length=120, pattern=r"^[^\r\n\t]+$"),
    AfterValidator(clean),
]
Content = Annotated[str, StringConstraints(min_length=1, max_length=2000), AfterValidator(clean)]


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def private(request):
            try:
                response = await handle(request)
            except RequestValidationError:
                # Default validation responses can echo a pasted credential.
                raise HTTPException(422, "请检查字段、格式、长度并移除密钥与控制字符。") from None
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return private


router = APIRouter(prefix="/projects/{project_id}/agent", tags=["agent"], route_class=PrivateRoute)


class AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class MemoryInput(AgentInput):
    category: Category
    title: Title
    content: Content
    pinned: StrictBool = False


class MemoryView(MemoryInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    source: str
    status: MemoryState
    source_session_id: UUID | None
    source_message_id: UUID | None
    updated_at: Instant


class ManualMemory(MemoryInput):
    request_id: Key


class MemoryEdit(AgentInput):
    title: Title | None = None
    content: Content | None = None
    pinned: StrictBool | None = None
    category: Category | None = None
    status: Literal["active", "archived"] | None = None


class MemoryImport(AgentInput):
    request_id: Key
    format: Literal["json", "markdown"]
    items: list[MemoryInput] | None = Field(None, min_length=1, max_length=50)
    text: str | None = None

    @model_validator(mode="after")
    def validate_mode(self) -> Self:
        if self.format == "json":
            if not self.items or self.text is not None:
                raise ValueError
        elif self.items is not None or not self.text or len(safe_text(self.text).encode()) > 32768:
            raise ValueError
        return self


class BatchStatus(AgentInput):
    request_id: Key
    memory_ids: list[UUID] = Field(min_length=1, max_length=50)
    reviewed_at: dict[UUID, Instant] | None = Field(default=None, max_length=50)
    status: Literal["active", "archived"]


class MemoryPreview(BaseModel):
    items: list[MemoryView]
    skipped: int


def lock_project(db, member):
    require_editor(member)
    pid = member.project_id
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(Project).filter_by(id=pid).values(name=Project.name))
    db.scalar(select(Project.id).filter_by(id=pid).with_for_update())


def reject_key(data):
    from app.harness.model_router import swanyo_settings

    config = swanyo_settings()
    if config and config._key.get_secret_value() in data.model_dump_json():
        raise HTTPException(422, "请移除密钥。")


def command(db, member, action, data, target=None):
    lock_project(db, member)
    reject_key(data)
    target = target or member.project_id
    digest = hashlib.sha256(
        json.dumps(data.model_dump(mode="json"), sort_keys=True).encode()
    ).hexdigest()
    key = dict(target_id=target, action="agent." + action, request_key=data.request_id)
    event = db.scalar(select(AuditEvent).filter_by(project_id=member.project_id, **key))
    if event:
        if event.actor_id != member.user_id or event.details["digest"] != digest:
            raise HTTPException(409, "请求编号与已有操作冲突。")
        return event.details, None

    def record(**info):
        log_event(
            db, member, key["action"], target, request_key=data.request_id, digest=digest, **info
        )
        db.flush()

    return None, record


def memory_query(pid, status=None, category=None, q=None):
    stmt = select(ProjectMemory).filter_by(project_id=pid)
    if status:
        stmt = stmt.filter_by(status=status)
    if category:
        stmt = stmt.filter_by(category=category)
    if q:
        stmt = stmt.where(
            ProjectMemory.title.icontains(q, autoescape=True)
            | ProjectMemory.content.icontains(q, autoescape=True)
        )
    return stmt.order_by(
        ProjectMemory.pinned.desc(), ProjectMemory.updated_at.desc(), ProjectMemory.id
    )


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def existing(db, pid):
    pairs = db.execute(select(ProjectMemory.title, ProjectMemory.content).filter_by(project_id=pid))
    titles, contents = set(), set()
    for title, content in pairs:
        titles.add(normalized(title))
        contents.add(normalized(content))
    return titles, contents


def markdown(text: str) -> list[MemoryInput]:
    # A heading names the paragraph below it. Each list item is a separate preference.
    rows = []
    heading = ""
    lines = []

    def emit():
        if lines:
            body = "\n".join(lines).strip()
            label = heading if heading and not listing else body.splitlines()[0][:120]
            rows.append(MemoryInput(category="preference", title=label, content=body))
            lines.clear()

    listing = False
    try:
        for raw in text.splitlines():
            line = raw.strip()
            header = re.fullmatch(r"#{1,6}\s+(.+)", line)
            bullet = re.fullmatch(r"(?:[-*+•]|\d+[.)、])\s*(.+)", line)
            if header or bullet or not line or (not heading and not listing):
                emit()
            if header:
                heading = header[1]
                listing = False
            elif bullet:
                listing = True
                lines.append(bullet[1])
            elif line:
                lines.append(line)
            else:
                if listing:
                    heading = ""
                listing = False
        emit()
    except ValueError:
        raise HTTPException(422, "请检查 Markdown 条目的标题、正文长度与敏感字段。") from None
    if not 1 <= len(rows) <= 50:
        raise HTTPException(422, "请提供 1-50 条有效记忆。")
    return rows


@router.get("/memories")
def memories(
    db: DB,
    member: Access,
    status: MemoryState | None = None,
    category: Category | None = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
) -> list[MemoryView]:
    return list(db.scalars(memory_query(member.project_id, status, category, q)))


@router.post("/memories", status_code=201)
def manual(data: ManualMemory, db: DB, member: Access) -> MemoryView:
    prior, record = command(db, member, "memory_created", data)
    if prior:
        return find_memory(db, member, UUID(prior["ident"]))
    row = ProjectMemory(
        project_id=member.project_id,
        created_by=member.user_id,
        source="user_manual",
        **data.model_dump(exclude={"request_id"}),
    )
    db.add(row)
    db.flush()
    record(ident=str(row.id))
    return row


def preview(db, member, ids, skipped):
    by_id = {
        str(row.id): row
        for row in db.scalars(
            select(ProjectMemory)
            .filter_by(project_id=member.project_id)
            .where(ProjectMemory.id.in_([UUID(i) for i in ids]))
        )
    }
    return MemoryPreview(items=[by_id[i] for i in ids if i in by_id], skipped=skipped)


@router.post("/memories/import")
def import_memories(data: MemoryImport, db: DB, member: Access) -> MemoryPreview:
    prior, record = command(db, member, "memory_import", data)
    if prior:
        return preview(db, member, prior["ids"], prior["skipped"])
    items = data.items or markdown(data.text)
    titles, contents = existing(db, member.project_id)
    rows = []
    for item in items:
        title, content = normalized(item.title), normalized(item.content)
        if title in titles or content in contents:
            continue
        rows.append(
            ProjectMemory(
                project_id=member.project_id,
                created_by=member.user_id,
                source="imported",
                status="proposed",
                **item.model_dump(),
            )
        )
        titles.add(title)
        contents.add(content)
    db.add_all(rows)
    db.flush()
    ids = [str(row.id) for row in rows]
    skipped = len(items) - len(rows)
    record(ids=ids, skipped=skipped)
    return MemoryPreview(items=rows, skipped=skipped)


@router.post("/memories/batch-status")
def batch(data: BatchStatus, db: DB, member: Access) -> MemoryPreview:
    prior, record = command(db, member, "memory_batch", data)
    if prior:
        return preview(db, member, prior["ids"], 0)
    rows = list(
        db.scalars(
            select(ProjectMemory)
            .filter_by(project_id=member.project_id)
            .where(ProjectMemory.id.in_(data.memory_ids))
        )
    )
    if len(rows) != len(data.memory_ids):
        raise HTTPException(404, "记忆不存在或重复。")
    if any(row.status != "proposed" for row in rows):
        raise HTTPException(409, "只能批量处理待采纳的提议。请刷新。")
    if data.reviewed_at is not None and any(
        data.reviewed_at.get(row.id) != MemoryView.model_validate(row).updated_at for row in rows
    ):
        raise HTTPException(409, "待采纳内容已修改。请刷新并重新核对。")
    for row in rows:
        row.status = data.status
        row.updated_at = now()
    record(ids=[str(i) for i in data.memory_ids], status=data.status)
    return preview(db, member, [str(i) for i in data.memory_ids], 0)


def find_memory(db, member, ident):
    row = db.scalar(select(ProjectMemory).filter_by(id=ident, project_id=member.project_id))
    if not row:
        raise HTTPException(404, "找不到本项目的记忆。")
    return row


@router.patch("/memories/{memory_id}")
def edit(memory_id: UUID, data: MemoryEdit, db: DB, member: Access) -> MemoryView:
    lock_project(db, member)
    row = find_memory(db, member, memory_id)
    reject_key(data)
    fields = data.model_dump(exclude_unset=True)
    if not fields or None in fields.values():
        raise HTTPException(422, "请选择要更新的记忆字段。")
    for key, value in fields.items():
        setattr(row, key, value)
    row.updated_at = now()
    log_event(db, member, "agent.memory_edited", row.id, fields=sorted(fields), status=row.status)
    db.flush()
    return row


@router.delete("/memories/{memory_id}")
def delete(memory_id: UUID, db: DB, member: Access) -> dict[str, bool]:
    lock_project(db, member)
    row = find_memory(db, member, memory_id)
    if row.status == "active":
        raise HTTPException(409, "请先归档这条记忆。")
    log_event(db, member, "agent.memory_deleted", row.id, previous=row.status)
    db.delete(row)
    return {"deleted": True}
