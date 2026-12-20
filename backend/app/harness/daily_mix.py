"""Local, project-scoped daily cuts. The batch owns dispatch, never G2 or selection."""

import json
import logging
from collections import Counter, deque
from datetime import UTC, timedelta
from hashlib import sha256
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.daily_config import DailyAutomationConfig
from app.harness import track_a, track_a_mix
from app.integrations.track_a.assignment import assignment, feasible
from app.models import DailyAutomationBatch as Batch
from app.models import Member, ResearchItem, TrackAMix, TrackARun, now

logger = logging.getLogger(__name__)
COOLDOWN = "素材库存紧张，已复用冷却期内素材"  # noqa: RUF001
EXHAUSTED = "可用素材组合已全部产出，建议补充新素材"  # noqa: RUF001
MISSING = "暂无库存充足的最新 A 线模板。请完成归因预检或补充可剪辑素材。"


def fingerprint(shots: list[dict]) -> str:
    sequence = sorted((s["slot"], str(UUID(str(s["asset_version_id"])))) for s in shots)
    return sha256(json.dumps(sequence, separators=(",", ":")).encode()).hexdigest()


class History:
    def __init__(self, db: Session, pid: UUID, days: int):
        self.used = set()
        self.cold = set()
        self.counts = Counter()
        self.days = days
        self.last_auto = {}
        cutoff = now() - timedelta(days=days)
        mix = TrackAMix
        rows = db.execute(
            select(
                mix.shots, mix.combo_fingerprint, mix.created_at, mix.run_id, mix.daily_batch_id
            ).filter_by(project_id=pid)
        )
        for shots, combo, stamp, run_id, bid in rows:
            stamp = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
            if bid:
                self.last_auto[run_id] = max(self.last_auto.get(run_id, stamp), stamp)
            # Old versions and manual revisions have no stored fingerprint.
            self.record(shots, combo or fingerprint(shots), stamp >= cutoff)

    def record(self, shots, combo, recent=True):
        self.used.add(combo)
        for shot in shots:
            key = UUID(str(shot["asset_version_id"]))
            self.counts[key] += 1
            if recent and self.days:
                self.cold.add(key)

    def choose(self, options):
        # Enumerate lazily by increasing number of cooled slots. Never build the
        # potentially exponential Cartesian product. Stop at the first unused cut.
        pools = [
            (
                [k for k in s.candidates if k not in self.cold],
                [k for k in s.candidates if k in self.cold],
            )
            for s in options
        ]
        low = [0] * (len(pools) + 1)
        high = low.copy()
        for i in reversed(range(len(pools))):
            low[i] = low[i + 1] + int(not pools[i][0])
            high[i] = high[i + 1] + int(bool(pools[i][1]))
        path = []
        sets = [s.candidates for s in options]
        if not feasible(sets, set()):
            return None

        def visit(i, remaining):
            if i == len(pools):
                shots = [
                    {"slot": slot.slot, "asset_version_id": str(vid), "start_ms": 0}
                    for slot, vid in zip(options, path, strict=True)
                ]
                digest = fingerprint(shots)
                return None if digest in self.used else (shots, digest)
            for cost, pool in enumerate(pools[i]):
                left = remaining - cost
                if not low[i + 1] <= left <= high[i + 1]:
                    continue
                for key in sorted(
                    pool, key=lambda k: (self.counts[k] + path.count(k), k in path, k)
                ):
                    if key in path or not feasible(sets[i + 1 :], set(path) | {key}):
                        continue
                    path.append(key)
                    result = visit(i + 1, left)
                    path.pop()
                    if result:
                        return result
            return None

        if self.cold:
            # Distinct assignment constrains the cooldown count across all slots.
            keys = list(dict.fromkeys(v for pool in sets for v in pool))
            best = assignment([{v: int(v in self.cold) for v in pool} for pool in sets], keys)
            low[0] = sum(v in self.cold for v in best)
        for cooled in range(low[0], high[0] + 1):
            if result := visit(0, cooled):
                return *result, bool(cooled)
        return None


def _templates(db, pid, history, strategy):
    # Rank before filtering so a newer shortage or explicit B route hides older templates.
    versions = (
        select(
            TrackARun.id,
            func.row_number()
            .over(partition_by=TrackARun.item_id, order_by=TrackARun.version.desc())
            .label("pos"),
        )
        .join(ResearchItem, ResearchItem.id == TrackARun.item_id)
        .where(ResearchItem.project_id == pid)
        .subquery()
    )
    runs = list(
        db.scalars(
            select(TrackARun)
            .join(versions, versions.c.id == TrackARun.id)
            .where(versions.c.pos == 1, TrackARun.code == 0, TrackARun.route.is_distinct_from("B"))
            .order_by(TrackARun.created_at.desc(), TrackARun.id)
        )
    )
    if strategy == "rotate_ready":
        runs.sort(
            key=lambda r: history.last_auto[r.id].timestamp() if r.id in history.last_auto else -1
        )
    return deque(runs)


def _one(db, member, batch, run, history, index):
    item = db.scalar(
        select(ResearchItem)
        .filter_by(id=run.item_id, project_id=member.project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    db.refresh(run)
    if not item or track_a.latest_preflight(db, item.id) != run:
        raise HTTPException(409, "预检已更新。")
    options, _ = track_a_mix._plan(db, item, run, allow_unrouted=True)
    choice = history.choose(options)
    if not choice:
        return None
    shots, digest, cooled = choice
    if run.route is None:
        # Record routing only if an actual version can be queued in this savepoint.
        track_a.choose(item.id, run.id, track_a.Handoff(route="A"), db, member)
    latest = db.scalar(track_a_mix._versions(run.id).limit(1))
    data = track_a_mix.MixRequest(
        request_key=uuid5(batch.id, f"mix:{index}"),
        previous_mix_id=latest.id if latest else None,
        shots=shots,
        audio_version_id=None,
        audio_rights=None,
        confirmed=False,
    )
    version = track_a_mix.submit(
        db,
        run,
        item,
        member,
        data,
        None,
        daily_batch_id=batch.id,
        combo_fingerprint=digest,
        voice_source=batch.summary_json.get("mix_audio_mode", "muted"),
    )
    return version.id, shots, digest, cooled


def prepare(
    db: Session, member: Member, batch: Batch, cfg: DailyAutomationConfig, warnings: list[str]
):
    """Called under the project writer lock, after warming and before committing."""
    existing = list(db.scalars(select(TrackAMix.id).filter_by(daily_batch_id=batch.id)))
    if existing:
        return [], "本批已有混剪记录。"
    used = db.scalar(
        select(func.count(TrackAMix.id))
        .join(Batch, Batch.id == TrackAMix.daily_batch_id)
        .where(Batch.project_id == member.project_id, Batch.batch_date == batch.batch_date)
    )
    remaining = cfg.daily_mix_quota - used
    if remaining <= 0:
        return [], "今日自动混剪配额已用完。"
    history = History(db, member.project_id, cfg.asset_cooldown_days)
    templates = _templates(db, member.project_id, history, cfg.mix_template_strategy)
    ids = []
    reason = MISSING
    while templates and len(ids) < remaining:
        run = templates.popleft()
        try:
            with db.begin_nested():
                result = _one(db, member, batch, run, history, len(ids))
        except HTTPException as exc:
            reason = f"预检 {str(run.id)[:8]} 已跳过。{exc.detail}"
        except Exception:
            logger.exception("Could not prepare daily template %s", run.id)
            reason = f"预检 {str(run.id)[:8]} 配片失败。请复核库存与版本。"
        else:
            if result:
                mid, shots, digest, cooled = result
                history.record(shots, digest)
                ids.append(mid)
                if cooled and COOLDOWN not in warnings:
                    warnings.append(COOLDOWN)
                if cfg.mix_template_strategy == "rotate_ready":
                    templates.append(run)
                else:
                    templates.appendleft(run)
                continue
            reason = EXHAUSTED
        if reason not in warnings:
            warnings.append(reason)
    if not ids and reason not in warnings:
        warnings.append(reason)
    return ids, reason if len(ids) < remaining else None


def dispatch(db: Session, bid: UUID, ids: list[UUID]):
    """No broker I/O inside the creation transaction. Isolate failures per version."""
    for mid in ids:
        try:
            if track_a_mix.enqueue(mid) is not False:
                continue
        except Exception:
            logger.exception("Daily mix queue unavailable for %s", mid)
        with db.begin():
            row = track_a_mix._lock(db, mid, "queued")
            if row and row.daily_batch_id == bid:
                track_a_mix._failure(db, row, "混剪队列不可用。请检查 Worker。")
