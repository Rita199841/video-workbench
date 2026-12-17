import json
from datetime import datetime
from typing import Annotated, Literal, Self, TypedDict
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
    with_config,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import DB, Access, Account, Username, log_event, membership, require_editor
from app.models import (
    AnalysisRun,
    AuditEvent,
    Budget,
    CostEntry,
    Member,
    Project,
    Reservation,
    StoryboardRun,
    TitleRewrite,
    User,
)

router = APIRouter(prefix="/projects", tags=["projects"])
cost_reviews = APIRouter(prefix="/cost-entries", tags=["costs"])
Label = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=128, pattern=r"^[^\x00]*$"),
]
Cents = Annotated[int, Field(strict=True, ge=0, le=10**12)]


@with_config(ConfigDict(extra="forbid"))
class PackConfig(TypedDict, total=False):
    locale: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)]
    brief: str | dict[str, JsonValue]
    tone: Annotated[str, StringConstraints(strip_whitespace=True, max_length=128)]
    banned_words: list[Label]
    conflicting_terms: list[Label]
    governance: dict[str, JsonValue]
    extensions: dict[str, JsonValue]


def checked_pack(pack: PackConfig) -> PackConfig:
    payload = json.dumps(pack, ensure_ascii=False, allow_nan=False)
    if len(payload.encode()) > 32768 or "\\u0000" in payload:
        raise ValueError("项目配置不能含空字符或超过 32 KiB。")
    if any(len(pack.get(k, [])) > 64 for k in ("banned_words", "conflicting_terms")):
        raise ValueError("每组词最多 64 项。")
    return pack


class ProjectData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Label
    product: Label
    pack_config: PackConfig = Field(default_factory=dict)
    claims: list[Label] = Field(default_factory=list, max_length=32)
    forbidden: list[Label] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def check(self) -> Self:
        checked_pack(self.pack_config)
        for field in ("locale", "tone"):
            if self.pack_config.get(field) == "":
                del self.pack_config[field]
        if len(set(self.forbidden + self.pack_config.get("banned_words", []))) > 64:
            raise ValueError("项目与配置合计最多 64 个不同禁词。")
        return self


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Label | None = None
    product: Label | None = None
    claims: list[Label] | None = Field(default=None, max_length=32)
    forbidden: list[Label] | None = Field(default=None, max_length=64)
    pack_config: PackConfig | None = None

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if not self.model_fields_set or any(
            getattr(self, f) is None for f in self.model_fields_set
        ):
            raise ValueError("请提供非空的更新字段。")
        if self.pack_config is not None:
            checked_pack(self.pack_config)
        return self


class ProjectView(ProjectData):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    role: str


class MemberChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Username
    role: Literal["member", "editor"]


def view(project: Project, role: str) -> ProjectView:
    return ProjectView(
        id=project.id,
        name=project.name,
        product=project.product,
        claims=project.claims,
        forbidden=project.forbidden,
        pack_config=project.pack_config,
        role=role,
    )


@router.get("")
def projects(db: DB, account: Account) -> list[ProjectView]:
    rows = db.execute(
        select(Project, Member.role)
        .join(Member)
        .where(Member.user_id == account.user_id)
        .order_by(Project.name, Project.id)
    )
    return [view(project, role) for project, role in rows]


@router.post("", status_code=201)
def create_project(data: ProjectData, db: DB, account: Account) -> ProjectView:
    project = Project(owner_id=account.user_id, **data.model_dump())
    db.add(project)
    db.flush()
    owner = Member(project_id=project.id, user_id=account.user_id, role="admin")
    db.add_all([owner, Budget(project_id=project.id)])
    log_event(db, owner, "project.created", project.id)
    return view(project, owner.role)


@router.get("/{project_id}")
def project_detail(db: DB, member: Access) -> ProjectView:
    return view(db.get_one(Project, member.project_id), member.role)


@router.patch("/{project_id}")
def update_project(data: ProjectPatch, db: DB, member: Access) -> ProjectView:
    require_editor(member)
    project = db.get_one(Project, member.project_id, with_for_update={"key_share": True})
    db.refresh(member, with_for_update={"read": True})
    require_editor(member)
    changes = data.model_dump(exclude_unset=True)
    if "pack_config" in changes:
        # Partial at the pack's top level. A supplied list or JSON subdocument replaces that field.
        changes["pack_config"] = {**project.pack_config, **changes["pack_config"]}
    try:
        validated = ProjectData.model_validate(
            {**view(project, member.role).model_dump(exclude={"id", "role"}), **changes}
        )
    except ValueError as exc:
        raise HTTPException(422, "合并后的配置或禁词超过限制。") from exc
    for key in changes:
        setattr(project, key, getattr(validated, key))
    log_event(db, member, "project.updated", project.id, fields=sorted(changes))
    return view(project, member.role)


@router.put("/{project_id}/members", status_code=204)
def set_member(data: MemberChange, db: DB, member: Access) -> None:
    if member.role != "admin":
        raise HTTPException(403, "只有项目管理员可以分配角色。")
    user = db.scalar(select(User).where(User.username == data.username, User.active))
    if user is None:
        raise HTTPException(404, "账号不存在。")
    if user.id == member.user_id:
        raise HTTPException(409, "不能更改项目所有者的角色。")
    db.merge(Member(project_id=member.project_id, user_id=user.id, role=data.role))
    log_event(db, member, "member.assigned", user.id, role=data.role)


@router.delete("/{project_id}/members/{username}", status_code=204)
def remove_member(username: Username, db: DB, member: Access) -> None:
    if member.role != "admin":
        raise HTTPException(403, "只有项目管理员可以移除成员。")
    target = db.scalar(
        select(Member)
        .join(User)
        .where(Member.project_id == member.project_id, User.username == username)
    )
    if not target:
        raise HTTPException(404, "成员不存在。")
    if target.user_id == member.user_id:
        raise HTTPException(409, "不能移除项目所有者。")
    log_event(db, member, "member.removed", target.user_id, role=target.role)
    db.delete(target)


class Limit(BaseModel):
    limit_cents: Cents


class Summary(BaseModel):
    project_id: UUID
    currency: Literal["CNY"] = "CNY"
    limit_cents: int
    available_cents: int
    reserved_cents: int
    confirmed_cents: int
    pending_count: int


def budget_row(db: Session, project_id: UUID) -> Budget:
    # All operations changing the available balance serialize on the same project row.
    return db.scalars(
        select(Budget)
        .where(Budget.project_id == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()


def summarize(db: Session, budget: Budget) -> Summary:
    pid = budget.project_id
    reserved = (
        db.scalar(
            select(func.sum(Reservation.amount_cents)).where(
                Reservation.project_id == pid, Reservation.released.is_(False)
            )
        )
        or 0
    )
    total, pending = db.execute(
        select(
            func.coalesce(func.sum(CostEntry.amount_cents), 0),
            func.count().filter(CostEntry.amount_cents.is_(None)),
        ).where(CostEntry.project_id == pid)
    ).one()
    return Summary(
        project_id=pid,
        limit_cents=budget.limit_cents,
        available_cents=max(0, budget.limit_cents - reserved - total),
        reserved_cents=reserved,
        confirmed_cents=total,
        pending_count=pending,
    )


@router.get("/{project_id}/cost-summary")
@router.get("/{project_id}/cost-budget")
def read_summary(db: DB, member: Access) -> Summary:
    return summarize(db, budget_row(db, member.project_id))


@router.put("/{project_id}/cost-budget")
def set_limit(data: Limit, db: DB, member: Access) -> Summary:
    require_editor(member)
    budget = budget_row(db, member.project_id)
    current = summarize(db, budget)
    if data.limit_cents < current.reserved_cents + current.confirmed_cents:
        raise HTTPException(409, "预算不能低于已确认和已预留的合计。")
    log_event(
        db,
        member,
        "budget.changed",
        member.project_id,
        before=budget.limit_cents,
        after=data.limit_cents,
    )
    budget.limit_cents = data.limit_cents
    return current.model_copy(
        update={
            "limit_cents": data.limit_cents,
            "available_cents": data.limit_cents - current.confirmed_cents - current.reserved_cents,
        }
    )


def reserve(db: Session, member: Member, request_key: str, amount_cents: int) -> Reservation:
    """Internal only. The service that prices a task must supply its stable request key."""
    if not request_key.strip() or amount_cents <= 0:
        raise ValueError("Invalid reservation")
    budget = budget_row(db, member.project_id)
    previous = db.scalar(
        select(Reservation).where(
            Reservation.project_id == member.project_id, Reservation.request_key == request_key
        )
    )
    if previous:
        if previous.amount_cents != amount_cents:
            raise HTTPException(409, "同一预留请求的金额不一致。")
        if previous.released:
            raise HTTPException(409, "预留已结束。不可重复使用。")
        return previous
    current = summarize(db, budget)
    if current.pending_count:
        raise HTTPException(409, "尚有待核实费用。暂停新增付费预留。")
    if current.available_cents < amount_cents:
        raise HTTPException(409, "项目可用预算不足。")
    item = Reservation(
        project_id=member.project_id, request_key=request_key, amount_cents=amount_cents
    )
    db.add(item)
    db.flush()
    log_event(db, member, "budget.reserved", item.id, amount_cents=amount_cents)
    return item


class ManualEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_key: Label
    tool: Label
    evidence: Label
    amount_cents: Cents | None = None


class EntryView(ManualEntry):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    actor_id: UUID
    project_id: UUID
    created_at: datetime
    reported_cents: Cents | None
    revision: int
    billing_status: Literal["pending", "confirmed"]


def entry_view(entry: CostEntry) -> EntryView:
    return EntryView(
        id=entry.id,
        actor_id=entry.actor_id,
        project_id=entry.project_id,
        created_at=entry.created_at,
        event_key=entry.event_key,
        tool=entry.tool,
        evidence=entry.evidence,
        amount_cents=entry.amount_cents,
        reported_cents=entry.reported_cents,
        revision=entry.revision,
        billing_status="pending" if entry.amount_cents is None else "confirmed",
    )


@router.get("/{project_id}/cost-entries")
def entries(db: DB, member: Access) -> list[EntryView]:
    return [
        entry_view(e)
        for e in db.scalars(
            select(CostEntry)
            .where(CostEntry.project_id == member.project_id)
            .order_by(CostEntry.created_at.desc())
        )
    ]


@router.post("/{project_id}/cost-entries")
def register_charge(data: ManualEntry, db: DB, member: Access) -> EntryView:
    require_editor(member)
    if data.event_key.startswith(("analysis:", "storyboard:", "title_rewrite:")):
        raise HTTPException(409, "自动任务的费用请在原记录上核实。")
    budget_row(db, member.project_id)
    previous = db.scalar(
        select(CostEntry).where(
            CostEntry.project_id == member.project_id, CostEntry.event_key == data.event_key
        )
    )
    submitted = data.model_dump(exclude={"amount_cents"})
    submitted["reported_cents"] = data.amount_cents
    if previous:
        if any(getattr(previous, key) != value for key, value in submitted.items()):
            raise HTTPException(409, "费用事件键已用于不同的记录。")
        return entry_view(previous)
    # Actual external charges must remain recordable even when over budget.
    entry = CostEntry(
        project_id=member.project_id,
        actor_id=member.user_id,
        amount_cents=data.amount_cents if member.role == "admin" else None,
        **submitted,
    )
    db.add(entry)
    db.flush()
    log_event(
        db,
        member,
        "charge.recorded",
        entry.id,
        reported_cents=data.amount_cents,
        amount_cents=entry.amount_cents,
    )
    return entry_view(entry)


class ReviewCharge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: Label
    expected_revision: int = Field(strict=True, ge=0)
    amount_cents: Cents
    reason: Label


@cost_reviews.post("/{entry_id}/reconcile")
def reconcile(entry_id: UUID, data: ReviewCharge, db: DB, account: Account) -> EntryView:
    pid = db.scalar(select(CostEntry.project_id).where(CostEntry.id == entry_id))
    if pid is None:
        raise HTTPException(404, "项目不存在或不可访问。")
    member = membership(pid, db, account)
    if member.role != "admin":
        raise HTTPException(403, "只有项目管理员可核实或更正费用。")
    # Load the current amount only after obtaining the same lock used for reservations.
    budget_row(db, pid)
    entry = db.get_one(CostEntry, entry_id)
    action = "charge.reconciled"
    previous = db.scalar(
        select(AuditEvent).where(
            AuditEvent.target_id == entry.id,
            AuditEvent.action == action,
            AuditEvent.request_key == data.request_key,
        )
    )
    changes = data.model_dump(exclude={"request_key"})
    if previous:
        if any(previous.details.get(k) != v for k, v in changes.items()):
            raise HTTPException(409, "同一核实请求的内容不一致。")
        return entry_view(entry)
    if entry.revision != data.expected_revision:
        raise HTTPException(409, "费用版本已变更。请刷新后重新核实。")
    before = entry.amount_cents
    log_event(
        db,
        member,
        action,
        entry.id,
        request_key=data.request_key,
        before_cents=before,
        delta_cents=data.amount_cents - (before or 0),
        **changes,
    )
    entry.amount_cents = data.amount_cents
    entry.revision += 1
    if before is None:
        table = {"storyboard": StoryboardRun, "title_rewrite": TitleRewrite}.get(
            entry.event_key.partition(":")[0], AnalysisRun
        )
        run = db.scalar(
            select(table)
            .where(table.project_id == pid, table.charge_id == entry.id)
            .with_for_update()
        )
        if run:
            db.get_one(Reservation, run.reservation_id).released = True
            if run.status == "needs_reconciliation":
                run.status = "failed"
                run.error = "本次请求未获得可用结果。费用已核实。"
            log_event(
                db,
                member,
                "budget.released",
                run.reservation_id,
                charge_id=str(entry.id),
                amount_cents=entry.amount_cents,
            )
    return entry_view(entry)
