"""Draft boundaries are editable. Only an explicitly routed, current preflight can render."""

import json
import re
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, Protocol
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets
from app.auth import DB, Account, log_event, require_editor
from app.catalog_rules import Product
from app.harness import daily_mix, track_a
from app.harness import track_a_mix as service
from app.integrations.media_prep import scene_detect
from app.integrations.media_prep.probe import probe_video
from app.integrations.track_a.adapter import Category, Line
from app.models import AuditEvent, TrackAMix
from app.research import StrictInput, accessible_item

router = APIRouter(tags=["track-a"])
Mode = Literal["visual_first", "voiceover_first"]


class DraftRequest(StrictInput):
    synthesis_mode: Mode
    category_code: Category
    sentences: list[dict] | None = Field(default=None, max_length=60)
    sentences_json: str | None = Field(default=None, max_length=120000)
    srt: str | None = Field(default=None, max_length=120000)


class Transcriber(Protocol):
    def __call__(self, local_mp4: Path) -> list[dict]: ...


class Draft(StrictInput):
    synthesis_mode: Mode
    asset_version_id: UUID
    segments: list[Line]
    duration_ms: int


def millis(value):
    h, m, s, ms = map(int, re.split(r"[:,.]", value))
    if m >= 60 or s >= 60:
        raise ValueError
    return ((h * 60 + m) * 60 + s) * 1000 + ms


def voice_lines(
    data, duration, previous=None, transcribe: Transcriber | None = None, local_mp4=None
):
    if sum(x is not None for x in (data.sentences, data.sentences_json, data.srt)) > 1:
        raise ValueError
    if data.srt is not None:
        raw = []
        for block in re.split(r"\n[ \t]*\n", data.srt.replace("\r", "").lstrip("\ufeff").strip()):
            hit = re.fullmatch(
                r"(?:\d+\n)?(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})\n(.+)",
                block,
                re.S,
            )
            if not hit:
                raise ValueError
            raw.append(dict(start_ms=millis(hit[1]), end_ms=millis(hit[2]), text=hit[3]))
    elif data.sentences_json is not None:
        raw = json.loads(data.sentences_json.lstrip("\ufeff"))
        if isinstance(raw, dict):
            raw = raw["sentences"]
    elif data.sentences is not None:
        raw = data.sentences
    elif previous:
        return [Line(**{k: s[k] for k in Line.model_fields}) for s in previous.segments]
    elif transcribe and local_mp4:
        raw = transcribe(local_mp4)
    else:
        raise ValueError
    if not isinstance(raw, list) or not 1 <= len(raw) <= 60:
        raise ValueError
    rows = []
    last = -1
    for row in raw:
        t = row["start_ms"] if "start_ms" in row else round(float(row["start"]) * 1000)
        end = row.get("end_ms", round(float(row["end"]) * 1000) if "end" in row else None)
        if (
            type(t) is not int
            or not last < t < duration
            or (end is not None and (type(end) is not int or not t < end <= duration))
        ):
            raise ValueError
        last = t if end is None else end - 1
        rows.append(
            Line(
                start_ms=t if rows else 0,
                text=row["text"],
                role="使用",
                category_code=data.category_code,
                visual="待核画面",
                technique="按句界切分",
                evidence="台词",
                why_effective="待人工确认",
            )
        )
    return rows


@router.post("/research-items/{item_id}/track-a/draft")
def draft(
    item_id: UUID, data: DraftRequest, db: DB, account: Account, store: assets.Store
) -> Draft:
    item, member = accessible_item(db, account, item_id)
    require_editor(member)
    if not item.asset_version_id:
        raise HTTPException(409, "请先绑定参考片。")
    vid = item.asset_version_id
    duration, *_ = track_a._media(db, item, vid, [])
    if duration > 300000:
        raise HTTPException(422, "请先将参考片缩短到 5 分钟内。")
    try:
        if data.synthesis_mode == "visual_first":
            if any(x is not None for x in (data.srt, data.sentences, data.sentences_json)):
                raise ValueError
            _, version = assets.preview_version(db, vid)
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "reference.mp4"
                with path.open("wb") as out:
                    assets.copy_original(store, version, out)
                shots = scene_detect.detect_shots(probe_video(path), source_id=str(vid))
            if not shots:
                raise ValueError
            # Keep the full duration when there are more than 60 cuts.
            size = min(len(shots), 60)
            lines = [
                Line(
                    start_ms=shots[i * len(shots) // size].start_ms,
                    text=f"镜头 {i + 1}",
                    role="使用",
                    category_code=data.category_code,
                    visual="待核画面",
                    technique="按转场切分",
                    evidence="视觉",
                    why_effective="待人工确认",
                )
                for i in range(size)
            ]
        else:
            lines = voice_lines(data, duration, track_a.latest_preflight(db, item.id))
        boundaries = [(r.start_ms * 30 + 500) // 1000 for r in lines] + [
            (duration * 30 + 500) // 1000
        ]
        if any(a >= b for a, b in pairwise(boundaries)):
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RuntimeError) as exc:
        raise HTTPException(422, "无法生成草稿。请核对参考片和不重叠的 1 至 60 段时间轴。") from exc
    return Draft(
        synthesis_mode=data.synthesis_mode,
        asset_version_id=vid,
        duration_ms=duration,
        segments=lines,
    )


class Batch(StrictInput):
    request_id: UUID = Field(default_factory=uuid4)
    count: int = Field(default=1, strict=True, ge=1, le=10)
    synthesis_mode: Mode = "voiceover_first"
    voice_source: Literal["muted", "own_audio", "reference_audio", "ugc_bed"] = "muted"
    product_code: Product | None = None
    audio_version_id: UUID | None = None
    audio_rights: str | None = Field(default=None, min_length=1, max_length=300)


class BatchResult(StrictInput):
    request_id: UUID
    requested: int
    generated: int
    mixes: list[service.MixView]
    reason: str | None


def dispatch(bind, ids):
    with Session(bind) as db:
        daily_mix.dispatch(db, None, ids)


@router.post("/track-a/runs/{run_id}/mixes/batch", status_code=202)
def batch(
    run_id: UUID, data: Batch, db: DB, account: Account, background: BackgroundTasks
) -> BatchResult:
    run, item, member = service._source(db, account, run_id, edit=True)
    digest = sha256(data.model_dump_json().encode()).hexdigest()
    old = db.scalar(
        select(AuditEvent).filter_by(
            action="track_a.batch", target_id=run_id, request_key=str(data.request_id)
        )
    )
    if old:
        if old.details["digest"] != digest or old.actor_id != member.user_id:
            raise HTTPException(409, "请求编号已用于其他批次。")
        rows = [
            service.MixView.model_validate(db.get_one(TrackAMix, UUID(i)))
            for i in old.details["ids"]
        ]
    else:
        policy = run.mix_policy or {}
        if data.product_code and data.product_code != policy.get("product_code", "common"):
            raise HTTPException(409, "请按目标产品重新预检。避免跨产品配片。")
        if data.synthesis_mode != policy.get("synthesis_mode", "voiceover_first"):
            raise HTTPException(409, "切分模式已改变。请先生成草稿并重新预检。")
        if data.voice_source == "own_audio":
            if not data.audio_version_id or not (data.audio_rights or "").strip():
                raise HTTPException(422, "请选择已授权音源并填写依据。")
        elif data.audio_version_id or data.audio_rights:
            raise HTTPException(422, "指定音源仅适用于自有音频模式。")
        latest = db.scalar(service._versions(run_id).limit(1))
        if latest and latest.status in service.PENDING:
            raise HTTPException(409, "已有混剪正在处理。")
        options, _ = service._plan(db, item, run)
        history = daily_mix.History(db, member.project_id, 0)
        rows = []
        prev = latest.id if latest else None
        for i in range(data.count):
            choice = history.choose(options)
            if not choice:
                break
            shots, combo, _ = choice
            request = service.MixRequest(
                request_key=uuid5(data.request_id, str(i)),
                previous_mix_id=prev,
                shots=shots,
                audio_version_id=data.audio_version_id,
                audio_rights=data.audio_rights,
                confirmed=True,
            )
            mix = service.submit(
                db,
                run,
                item,
                member,
                request,
                None,
                combo_fingerprint=combo,
                batch_request=data.request_id,
                voice_source=data.voice_source,
            )
            history.record(shots, combo)
            rows.append(mix)
            prev = mix.id
        ids = [s.id for s in rows]
        log_event(
            db,
            member,
            "track_a.batch",
            run_id,
            request_key=str(data.request_id),
            digest=digest,
            ids=list(map(str, ids)),
            voice_source=data.voice_source,
        )
        if ids:
            background.add_task(dispatch, db.get_bind(), ids)
    return BatchResult(
        request_id=data.request_id,
        requested=data.count,
        generated=len(rows),
        mixes=rows,
        reason=daily_mix.EXHAUSTED if len(rows) < data.count else None,
    )
