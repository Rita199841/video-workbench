"""Durable Beijing-day preparation. Never advance past the first trend evidence gate."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as postgres
from sqlalchemy.dialects.sqlite import insert as sqlite
from sqlalchemy.orm import Session

from app import research
from app.auth import log_event, require_editor
from app.daily_config import DailyAutomationConfig, rules
from app.harness import daily_mix, media_proxy, orchestrator, paid
from app.harness.orchestration_inputs import Create, RunInputs, Trend
from app.harness.orchestration_services import PlanningContext
from app.integrations.viral_pool import (
    SHANGHAI,
    MCPSorftimeClient,
    SorftimeClient,
)
from app.integrations.viral_pool.collection import collect, estimate
from app.models import (
    Asset,
    AssetVersion,
    AuditEvent,
    Member,
    OrchestratorRun,
    Project,
    ResearchItem,
    now,
)
from app.models import DailyAutomationBatch as Batch


def today():
    return now().astimezone(SHANGHAI).date()


def _lock(db, pid):
    # SQLite ignores FOR UPDATE. Take the writer lock before looking up request
    # receipts and calculating extra slots, without changing any project fields.
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(Project).where(Project.id == pid).values(name=Project.name))
    return db.scalars(
        select(Project)
        .filter_by(id=pid)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    ).one()


def claim(db: Session, member: Member, day, *, request_id=None, extra=False, task=None):
    require_editor(member)
    pid = member.project_id
    _lock(db, pid)
    paid.lock_editor(db, pid, member.user_id)
    lookup = dict(target_id=pid, action="daily.requested", request_key=request_id)
    if request_id:
        previous = db.scalar(select(AuditEvent).filter_by(**lookup))
        if previous:
            if (
                previous.actor_id != member.user_id
                or previous.details["extra"] != extra
                or previous.details.get("task") != task
            ):
                raise HTTPException(409, "该请求编号已用于其他操作。")
            return db.get_one(Batch, UUID(previous.details["batch_id"])), False
    slot = 1
    if extra:
        slot = 1 + (
            db.scalar(select(func.max(Batch.slot_index)).filter_by(project_id=pid, batch_date=day))
            or 0
        )
    if task:
        slot = max(2, slot)
    key = dict(project_id=pid, batch_date=day, slot_index=slot)
    insert = postgres if db.get_bind().dialect.name == "postgresql" else sqlite
    bid = db.scalar(
        insert(Batch)
        .values(
            **key,
            id=uuid4(),
            actor_id=member.user_id if request_id else None,
            summary_json={"task": task} if task else {},
            trigger_mode="manual" if request_id else "scheduled",
        )
        .on_conflict_do_nothing(index_elements=["project_id", "batch_date", "slot_index"])
        .returning(Batch.id)
    )
    row = db.scalars(select(Batch).filter_by(**key)).one()
    if bid:
        log_event(db, member, "daily.queued", bid, slot=slot, trigger=row.trigger_mode)
    if request_id:
        log_event(
            db,
            member,
            "daily.requested",
            pid,
            request_key=request_id,
            batch_id=str(row.id),
            extra=extra,
            task=task,
        )
    return row, bool(bid)


def send_batch(bid):
    from app.workers.tasks import prepare_daily

    try:
        prepare_daily.apply_async(args=[str(bid)], queue="video-workbench", retry=False)
    except Exception:
        # The queued row is the outbox. Beat retries delivery without another batch.
        return False
    return True


def _mix_enabled(cfg):
    return cfg.auto_track_a_mix and cfg.daily_mix_quota > 0


def _scheduled(cfg):
    return cfg.enabled or _mix_enabled(cfg)


def _research_enabled(cfg):
    # Manual trials for legacy projects keep their original behavior. An A-only
    # trial must never spend points on saved queries from an inactive B line.
    return not cfg.auto_track_a_mix or (cfg.enabled and cfg.daily_video_quota > 0)


def scan(db: Session, current: datetime | None = None):
    ts = current or now()
    local = ts.astimezone(SHANGHAI)
    day = local.date()
    with db.begin():
        seen = (
            select(Batch.id)
            .where(Batch.project_id == Project.id, Batch.batch_date == day, Batch.slot_index == 1)
            .exists()
        )
        rows = db.execute(select(Project.id, Project.pack_config).where(~seen)).all()
        retry = list(
            db.scalars(
                select(Batch.id).where(
                    ((Batch.status == "queued") & (Batch.updated_at < ts - timedelta(minutes=2)))
                    | (
                        (Batch.status == "running")
                        & (Batch.updated_at < ts - timedelta(minutes=10))
                    )
                )
            )
        )
    for pid, pack in rows:
        try:
            cfg = rules(pack)
            if not _scheduled(cfg) or local.strftime("%H:%M") < cfg.run_time_local:
                continue
            with db.begin():
                p = _lock(db, pid)
                cfg = rules(p.pack_config)
                member = db.get(Member, (pid, p.owner_id))
                if (
                    not member
                    or not _scheduled(cfg)
                    or local.strftime("%H:%M") < cfg.run_time_local
                ):
                    continue
                batch, created = claim(db, member, day)
                if created:
                    retry.append(batch.id)
        except (ValidationError, HTTPException):
            continue
    for bid in retry:
        send_batch(bid)
    return len(retry)


def _operator(db, row, p):
    uid = row.actor_id or p.owner_id
    paid.lock_editor(db, p.id, uid)
    return db.get_one(Member, (p.id, uid))


def _fetch(cfg: DailyAutomationConfig, day, client: SorftimeClient | None):
    if not cfg.sorftime_queries:
        return [], "未设置 Sorftime 查询词。"
    try:
        service = client or MCPSorftimeClient()
        count, scored = collect(
            service,
            cfg.sorftime_mode,
            cfg.sorftime_queries,
            cfg.sorftime_site,
            cfg.sorftime_pages,
            day,
            cfg,
        )
        if count and not scored:
            return [], "Sorftime 无可用来源。"
        return scored, None
    except Exception:
        # Do not persist endpoint, headers, raw payloads or provider exceptions.
        return [], "Sorftime MCP 未配置、超时或不可用。"


def acquire(db, member, rows, origin):
    pid = member.project_id
    existing = {
        r.source_key: r
        for r in db.scalars(
            select(ResearchItem)
            .filter_by(project_id=pid)
            .order_by(ResearchItem.created_at, ResearchItem.id)
        )
    }
    by_video = {
        r.metrics_json["video_id"]: r
        for r in existing.values()
        if r.metrics_json
        and r.metrics_json.get("source") in {"sorftime", "tts_official"}
        and r.metrics_json.get("video_id")
    }
    added = []
    acquired = {}
    for r in rows:
        try:
            source = research.Source(source_type="viral_pool", source_url=r["source_url"])
        except ValidationError:
            continue
        url = str(source.source_url)
        key = research.source_key(url)
        item = existing.get(key) or by_video.get(r["video_id"])
        if not item:
            item = ResearchItem(
                id=uuid4(),
                project_id=pid,
                actor_id=member.user_id,
                source_url=url,
                source_key=key,
                source_type="viral_pool",
            )
            db.add(item)
            existing[key] = item
            added.append(str(item.id))
            log_event(db, member, "research.link", item.id, asset_version_id=None, origin=origin)
        if item.id in acquired:
            continue
        previous = item.metrics_json or {}
        sorftime = previous.get("sorftime", previous)
        if (sorftime.get("observed_at") or "") > (r.get("observed_at") or ""):
            continue
        # Keep an existing manual link's provenance and any bound MP4 intact.
        item.metrics_json = {k: v for k, v in r.items() if k not in ("source_url", "evidence_id")}
        # Keep a promoted offline observation separate from refreshed public metrics.
        tts = previous if previous.get("source") == "tts_official" else previous.get("tts")
        if tts and tts["video_id"] == r["video_id"]:
            item.metrics_json["tts"] = {k: v for k, v in tts.items() if k != "sorftime"}
        item.evidence_id = r["evidence_id"]
        acquired[item.id] = (item, r)
    db.flush()
    return added, list(acquired.values())


def _warm(db, member, store):
    versions = (
        select(
            AssetVersion.id.label("vid"),
            func.row_number()
            .over(
                partition_by=AssetVersion.asset_id,
                order_by=(AssetVersion.created_at.desc(), AssetVersion.id.desc()),
            )
            .label("pos"),
        )
        .join(Asset)
        .where(
            Asset.project_id == member.project_id,
            Asset.scope.in_(["internal_original", "licensed_editable"]),
        )
        .subquery()
    )
    ids = list(
        db.scalars(
            select(AssetVersion.id)
            .join(versions, versions.c.vid == AssetVersion.id)
            .where(versions.c.pos == 1, AssetVersion.proxy_720.is_(None))
            .order_by(AssetVersion.created_at.desc(), AssetVersion.id)
            .limit(5)
        )
    )
    tickets = []
    for vid in ids:
        _, ticket = media_proxy.prepare(db, member, store, vid)
        if ticket:
            tickets.append((vid, ticket))
    return tickets


def _trend(row, cfg):
    if not row:
        return Trend(evidence="来自已有参考池。无本次 Sorftime 指标。")
    metrics = [
        ("日均播放", "views_per_day", ",.2f"),
        ("互动率", "engagement_rate", ".2%"),
        ("池内排名", "rank", "d"),
        ("综合分", "score", ".2f"),
    ]
    evidence = " · ".join(
        label + " " + (format(row[key], spec) if row[key] is not None else "未知")
        for label, key, spec in metrics
    )
    return Trend(
        market=cfg.sorftime_site,
        evidence=evidence + " · " + row["reason"] + " · " + row["evidence_id"],
        attention=(row["views"] > 0 if row["views"] is not None else None),
    )


def _build_runs(db, member, batch, candidates, cfg):
    pid = member.project_id
    used = (
        db.scalar(
            select(func.sum(Batch.runs_created)).filter_by(
                project_id=pid, batch_date=batch.batch_date
            )
        )
        or 0
    )
    quota = max(0, cfg.daily_video_quota - used)
    if not quota:
        return []
    sources = select(OrchestratorRun.context_json["source"]["research_item_id"].as_string()).where(
        OrchestratorRun.project_id == pid
    )
    booked = set(db.scalars(sources))
    runs = []
    for item, score in candidates:
        if str(item.id) in booked:
            continue
        key = f"daily:{batch.batch_date}:{batch.slot_index}:{item.id}"
        cmd = Create(
            request_id=key,
            track="b",
            goal="每日备料 · 审核趋势证据",
            research_item_id=item.id,
            inputs=RunInputs(trend=_trend(score, cfg)),
        )
        run = orchestrator.daily_trend(PlanningContext(db, member), cmd, batch.id)
        if score:
            run.context_json = {
                **run.context_json,
                "daily_score": {
                    k: score[k]
                    for k in ("views_per_day", "engagement_rate", "viral_rank", "viral_score")
                },
            }
        runs.append(run)
        booked.add(str(item.id))
        if len(runs) >= quota:
            break
    return runs


def _research(db, member, row, cfg, scored, warning):
    warnings = []
    row.fetched_count = len(scored)
    added, candidates = [], []
    if warning:
        row.acquisition_status = {
            "existing_pool": "fallback_existing",
            "skip_research": "skipped",
            "fail": "failed",
        }[cfg.fallback_mode]
        warnings.append(
            warning
            + {
                "existing_pool": "已回退到现有爆款池。",
                "skip_research": "已跳过采集。",
                "fail": "已按规则停止 B 线采集。",
            }[cfg.fallback_mode]
        )
        if cfg.fallback_mode == "existing_pool":
            candidates = [
                (r, None)
                for r in db.scalars(
                    select(ResearchItem)
                    .filter_by(project_id=member.project_id, source_type="viral_pool")
                    .order_by(ResearchItem.created_at.desc(), ResearchItem.id)
                )
                if (r.metrics_json or {}).get("pool") in ("ranked", "high_views")
            ]
    else:
        row.acquisition_status = "sorftime_mcp"
        added, acquired = acquire(db, member, scored, "daily")
        candidates = [
            (item, r)
            for item, r in acquired
            if item.source_type == "viral_pool" and r["pool"] in ("ranked", "high_views")
        ]
    row.new_research_count = len(added)
    log_event(
        db,
        member,
        "daily.acquisition",
        row.id,
        source=row.acquisition_status,
        fetched=row.fetched_count,
        planned_points=estimate(cfg.sorftime_mode, cfg.sorftime_queries, cfg.sorftime_pages)[1],
        added=len(added),
        warnings=warnings,
    )
    return added, candidates, warnings


def _finish(db, member, row, cfg, scored, warning, store):
    tickets, runs, added, warnings, ids = [], [], [], [], []
    skipped = None
    active = _mix_enabled(cfg)
    research = _research_enabled(cfg)
    if active:
        # Freeze sound before submit() builds the first view and audit event.
        row.summary_json = {**row.summary_json, "mix_audio_mode": cfg.mix_audio_mode}
        try:
            with db.begin_nested():
                tickets = _warm(db, member, store)
        except Exception:
            tickets = []
            warnings.append("代理预热失败。自动混剪仍使用原片。")
        try:
            with db.begin_nested():
                ids, skipped = daily_mix.prepare(db, member, row, cfg, warnings)
        except Exception:
            ids = []
            skipped = "A 线配片未完成。请复核预检与授权素材。"
            warnings.append(skipped)
    if research:
        try:
            with db.begin_nested():
                added, candidates, notes = _research(db, member, row, cfg, scored, warning)
                if row.acquisition_status != "failed":
                    if not active:
                        tickets = _warm(db, member, store)
                    runs = _build_runs(db, member, row, candidates, cfg)
            warnings.extend(notes)
        except Exception:
            if not active:
                raise
            added, runs = [], []
            row.acquisition_status = "failed"
            warnings.append("B 线备料失败。已保留独立的 A 线任务。")
    if row.acquisition_status == "failed" and not active:
        row.status = "failed"
    elif not (runs or added or tickets or ids):
        row.status = "skipped"
    else:
        row.status = "degraded_ready" if warnings else "ready_for_review"
    row.proxies_queued = len(tickets)
    row.runs_created = len(runs)
    row.summary_json = {
        **({"task": row.summary_json["task"]} if row.summary_json.get("task") else {}),
        "tasks": (["collection"] if research else []) + (["track_a_mix"] if active else []),
        "warnings": warnings,
        "mix_queued": len(ids),
        "mix_ids": [str(mid) for mid in ids],
        "mix_skipped_reason": skipped,
        "mix_audio_mode": cfg.mix_audio_mode,
        "new_item_ids": added,
        "proxy_ids": [str(vid) for vid, _ in tickets],
        "run_ids": [str(r.id) for r in runs],
        "go_pilot": sum(
            r.context_json.get("trend_validation", {}).get("recommendation") == "GO_PILOT"
            for r in runs
        ),
    }
    log_event(
        db,
        member,
        "daily.finished",
        row.id,
        status=row.status,
        runs=len(runs),
        proxies=len(tickets),
        mixes=len(ids),
    )
    return tickets, ids


def execute(db: Session, store, bid: UUID, client: SorftimeClient | None = None):
    """Claim a lease, fetch without holding any lock, commit all local effects together."""
    with db.begin():
        lease, stamp = str(uuid4()), now()
        # A single compare-and-set claims the lease even on SQLite.
        task = (db.scalar(select(Batch.summary_json).where(Batch.id == bid)) or {}).get("task")
        scope = {"task": task} if task else {}
        previous = db.scalar(select(Batch.status).where(Batch.id == bid))
        row = db.scalar(
            update(Batch)
            .where(
                Batch.id == bid,
                (Batch.status == "queued")
                | (
                    (Batch.status == "running") & (Batch.updated_at < stamp - timedelta(minutes=10))
                ),
            )
            .values(status="running", summary_json={"lease": lease, **scope}, updated_at=stamp)
            .returning(Batch)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        if row is None:
            return
        pid, day = row.project_id, row.batch_date
        p = db.get_one(Project, pid)
        uid = row.actor_id or p.owner_id
        original = cfg = rules(p.pack_config)
        if task == "collection":
            cfg = cfg.model_copy(update={"auto_track_a_mix": False})
        if task == "track_a_mix":
            cfg = cfg.model_copy(update={"auto_track_a_mix": True, "enabled": False})
        actor = Member(project_id=pid, user_id=uid)
        log_event(db, actor, "daily.started", bid)
        try:
            _operator(db, row, p)
        except HTTPException:
            row.status = "failed"
            row.summary_json = {**scope, "warnings": ["操作者已停用或无编辑权限。"]}
            log_event(db, actor, "daily.failed", bid, reason="permission")
            return
        if day != today() or (row.trigger_mode == "scheduled" and not _scheduled(cfg)):
            row.status = "skipped"
            row.summary_json = {**scope, "warnings": ["日期已变更或规则已停用。"]}
            log_event(db, actor, "daily.skipped", bid)
            return
    scored, warning = [], None
    if _research_enabled(cfg):
        scored, warning = (
            ([], "上次采集回执不明。未自动重试。")
            if previous == "running"
            else _fetch(cfg, day, client)
        )
    try:
        with db.begin():
            project = _lock(db, pid)
            row = db.scalar(
                select(Batch)
                .filter_by(id=bid)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if row.status != "running" or row.summary_json.get("lease") != lease:
                return
            member = _operator(db, row, project)
            if day != today() or original != rules(project.pack_config):
                row.status = "skipped"
                row.summary_json = {**scope, "warnings": ["规则或日期已变更。请人工重试。"]}
                log_event(db, member, "daily.skipped", bid)
                return
            tickets, mix_ids = _finish(db, member, row, cfg, scored, warning, store)
    except Exception:
        with db.begin():
            row = db.scalar(select(Batch).filter_by(id=bid).with_for_update())
            if row.status == "running" and row.summary_json.get("lease") == lease:
                row.status = "failed"
                row.summary_json = {**scope, "warnings": ["本地备料未完成。已回滚入池与建单。"]}
                log_event(db, Member(project_id=pid, user_id=uid), "daily.failed", bid)
        raise
    daily_mix.dispatch(db, bid, mix_ids)
    for vid, ticket in tickets:
        try:
            media_proxy.dispatch(db, pid, vid, ticket)
        except HTTPException:
            with db.begin():
                row = db.get_one(Batch, bid, with_for_update=True)
                row.status = "degraded_ready"
                row.summary_json = {
                    **row.summary_json,
                    "warnings": [*row.summary_json["warnings"], "代理队列不可用。请在素材页重试。"],
                }
