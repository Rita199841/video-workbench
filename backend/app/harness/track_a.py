"""Versioned, local attribution on an existing reference. No model or render dispatch."""

from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets
from app.auth import DB, Account, log_event, require_editor
from app.catalog_rules import Product
from app.core.config import get_settings
from app.integrations.track_a.adapter import ENGINE, Category, Line, Outcome, preflight
from app.integrations.track_a.assignment import Clip, allocate
from app.models import Asset, AssetVersion, Project, ResearchItem, TrackAMix, TrackARun
from app.research import StrictInput, accessible_item

router = APIRouter(prefix="/research-items/{item_id}/track-a", tags=["track-a"])
Route = Literal["A", "B"]


class Stock(StrictInput):
    asset_version_id: UUID
    category_code: Category


class DecodeRequest(StrictInput):
    product_code: Product | None = None
    synthesis_mode: Literal["visual_first", "voiceover_first"] = "voiceover_first"
    request_key: UUID
    asset_version_id: UUID
    previous_run_id: UUID | None
    segments: list[Line] = Field(min_length=1, max_length=60)
    inventory: list[Stock] | None = Field(default=None, max_length=100)


class Handoff(StrictInput):
    route: Route


class DecodeView(Outcome):
    product_code: str | None = None
    synthesis_mode: str = "voiceover_first"
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    item_id: UUID
    version: int
    previous_a_run_id: UUID | None = None
    engine: str
    asset_version_id: UUID
    inventory: list[Stock]
    route: Route | None
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def latest_preflight(db: Session, item_id: UUID) -> TrackARun | None:
    return db.scalar(
        select(TrackARun)
        .where(TrackARun.item_id == item_id)
        .order_by(TrackARun.version.desc())
        .limit(1)
    )


def _edit(db: DB, item_id: UUID, account: Account):
    item, member = accessible_item(db, account, item_id)
    require_editor(member)
    # Serialize check and handoff for this reference only, including the first version.
    db.refresh(item, with_for_update=True)
    if not item.asset_version_id:
        raise HTTPException(409, "请先绑定参考 MP4。")
    return item, member


def _media(
    db: Session, item: ResearchItem, version_id: UUID, inventory: list[Stock]
) -> tuple[int, list[tuple[str, int]], str, dict[UUID, AssetVersion]]:
    if item.asset_version_id != version_id:
        raise HTTPException(409, "参考版本已变更。请重新打开。")
    reference, source = assets.preview_version(db, version_id)
    if (
        reference.project_id != item.project_id
        or reference.reference_url != item.source_url
        or reference.scope != "reference_only"
    ):
        raise HTTPException(409, "参考来源已变更。请重新核对。")

    ids = [stock.asset_version_id for stock in inventory]
    # Use a project-scoped query. Do not expose the existence of foreign versions.
    rows = db.execute(
        select(AssetVersion, Asset)
        .join(Asset, Asset.id == AssetVersion.asset_id)
        .where(
            AssetVersion.id.in_(ids),
            Asset.project_id == item.project_id,
            Asset.scope.in_(("internal_original", "licensed_editable")),
        )
    )
    by_id = {v.id: (v, a) for v, a in rows}
    if len(by_id) != len(ids):
        raise HTTPException(422, "请选择不重复的本项目自有或可编辑素材。")
    hashes = {source.sha256}
    pool = []
    digest = sha256(f"{version_id}:{source.sha256}:{source.duration_ms}".encode())
    for stock in inventory:
        clip, asset = by_id[stock.asset_version_id]
        if (
            clip.sha256 in hashes
            or clip.storage_key != assets.original_key(asset, clip.id)
            or not 0 < clip.size_bytes <= get_settings().upload_bytes
            or clip.duration_ms <= 0
        ):
            raise HTTPException(422, "素材重复、与参考片相同或版本不可用。")
        hashes.add(clip.sha256)
        pool.append((stock.category_code, clip.duration_ms))
        digest.update(
            f"|{clip.id}:{clip.sha256}:{clip.duration_ms}:{asset.scope}:{stock.category_code}".encode()
        )
    return source.duration_ms, pool, digest.hexdigest(), {k: v for k, (v, _) in by_id.items()}


def checked_stock(db: Session, item: ResearchItem, row: TrackARun) -> dict[UUID, AssetVersion]:
    """Use the same project, scope, identity and duration checks at every handoff."""
    inventory = [Stock.model_validate(s) for s in row.inventory]
    _, _, current_hash, clips = _media(db, item, row.asset_version_id, inventory)
    if row.engine != ENGINE or row.media_hash != current_hash:
        raise HTTPException(409, "预检规则或素材已变化。请重新预检。")
    return clips


def _view(db: Session, row: TrackARun) -> DecodeView:
    result = DecodeView.model_validate(row)
    result.product_code = (row.mix_policy or {}).get("product_code")
    result.synthesis_mode = (row.mix_policy or {}).get("synthesis_mode", "voiceover_first")
    # Skip earlier checks with no production record, even when the latest route is B.
    result.previous_a_run_id = db.scalar(
        select(TrackARun.id)
        .where(
            TrackARun.item_id == row.item_id,
            TrackARun.version < row.version,
            select(TrackAMix.id).where(TrackAMix.run_id == TrackARun.id).exists(),
        )
        .order_by(TrackARun.version.desc())
        .limit(1)
    )
    return result


@router.get("/handoff")
def handoff(item_id: UUID, db: DB, account: Account) -> DecodeView | None:
    """Recover only the current handoff. A new preflight supersedes the old route."""
    item, _ = accessible_item(db, account, item_id)
    row = latest_preflight(db, item_id)
    if not row or row.route != "B" or row.asset_version_id != item.asset_version_id:
        return None
    # Restoring an existing B decision needs only its reference, not the A inventory.
    _media(db, item, row.asset_version_id, [])
    return _view(db, row)


@router.get("/{run_id}")
def by_version(item_id: UUID, run_id: UUID, db: DB, account: Account) -> DecodeView:
    accessible_item(db, account, item_id)
    row = db.get(TrackARun, run_id)
    if not row or row.item_id != item_id:
        raise HTTPException(404, "找不到此参考的预检版本。")
    return _view(db, row)


@router.get("")
def latest(item_id: UUID, db: DB, account: Account) -> DecodeView | None:
    accessible_item(db, account, item_id)
    row = latest_preflight(db, item_id)
    return _view(db, row) if row else None


@router.post("")
def check(item_id: UUID, data: DecodeRequest, db: DB, account: Account) -> DecodeView:
    item, member = _edit(db, item_id, account)
    latest_run = latest_preflight(db, item_id)
    prior = db.scalar(
        select(TrackARun).where(
            TrackARun.item_id == item_id, TrackARun.request_key == data.request_key
        )
    )
    fingerprint = sha256(data.model_dump_json(exclude_unset=True).encode()).hexdigest()
    if prior:
        if prior.actor_id != member.user_id or prior.input_hash != fingerprint:
            raise HTTPException(409, "请求编号已用于其他输入。请重新核对。")
        if prior != latest_run:
            raise HTTPException(409, "已有更新的预检。请重新打开。")
        return _view(db, prior)
    if data.previous_run_id != (latest_run.id if latest_run else None):
        raise HTTPException(409, "拆解已更新。请重新打开后核对。")

    stock = data.inventory
    query = (
        select(AssetVersion, Asset)
        .join(Asset, Asset.id == AssetVersion.asset_id)
        .where(
            Asset.project_id == item.project_id,
            Asset.scope.in_(("internal_original", "licensed_editable")),
        )
    )
    if stock is None:
        if data.product_code:
            query = query.where(Asset.product_code.in_([data.product_code, "common"]))
        _, reference = assets.preview_version(db, data.asset_version_id)
        seen_hashes = {reference.sha256}
        seen_assets = set()
        rows = []
        for version, asset in db.execute(
            query.where(Asset.category_code.is_not(None)).order_by(
                AssetVersion.created_at.desc(), AssetVersion.id
            )
        ):
            if version.sha256 in seen_hashes or asset.id in seen_assets:
                continue
            seen_hashes.add(version.sha256)
            seen_assets.add(asset.id)
            rows.append((version, asset))
        stock = [Stock(asset_version_id=v.id, category_code=a.category_code) for v, a in rows]
    else:
        rows = db.execute(
            query.where(AssetVersion.id.in_([s.asset_version_id for s in stock]))
        ).all()
    duration, pool, media_hash, _ = _media(db, item, data.asset_version_id, stock)
    pack = db.get_one(Project, item.project_id).pack_config
    declared = {s.asset_version_id: s.category_code for s in stock}
    if any(a.category_code and a.category_code != declared[v.id] for v, a in rows):
        raise HTTPException(422, "素材分类与项目素材库不一致。")
    clips = [Clip(v.id, a.id, a.product_code, declared[v.id], v.duration_ms) for v, a in rows]
    products = {c.product for c in clips} - {"common"}
    if not data.product_code and len(products) > 1:
        raise HTTPException(422, "素材涉及多个产品。请限定产品分组。")
    product = data.product_code or next(iter(products), "common")
    fallbacks = pack.get("category_fallback_map", {})
    common = {
        k for k, v in pack.get("category_catalog", {}).items() if v.get("scope") == "common"
    } | {"COMMON"}
    try:
        result = preflight(str(data.asset_version_id), duration, data.segments, pool)
    except ValueError as exc:
        raise HTTPException(422, "证据错误。请检查起点、口播与参考片时长。") from exc

    choices = allocate(result.segments, clips, product, fallbacks, common)
    result.code = 0 if all(choices) else 3
    row = TrackARun(
        mix_policy=dict(
            product_code=product,
            synthesis_mode=data.synthesis_mode,
            choices=choices,
            fallback_map=fallbacks,
            common_codes=sorted(common),
            stock={str(v.id): [a.product_code, a.category_code] for v, a in rows},
        ),
        item_id=item.id,
        actor_id=member.user_id,
        asset_version_id=data.asset_version_id,
        version=latest_run.version + 1 if latest_run else 1,
        request_key=data.request_key,
        engine=ENGINE,
        input_hash=fingerprint,
        media_hash=media_hash,
        inventory=[entry.model_dump(mode="json") for entry in stock],
        segments=[s.model_dump() for s in result.segments],
        code=result.code,
    )
    db.add(row)
    db.flush()
    log_event(
        db,
        member,
        "track_a.checked",
        row.id,
        item_id=str(item_id),
        version=row.version,
        code=row.code,
        engine=row.engine,
        request_key=str(row.request_key),
    )
    return _view(db, row)


@router.post("/{run_id}/route")
def choose(item_id: UUID, run_id: UUID, data: Handoff, db: DB, account: Account) -> DecodeView:
    item, member = _edit(db, item_id, account)
    row = latest_preflight(db, item_id)
    if not row or row.id != run_id:
        raise HTTPException(409, "请选择当前参考下最新的预检版本。")
    if row.route:
        if row.route != data.route:
            raise HTTPException(409, "已选产线。更换前请重新预检。")
        return _view(db, row)
    if data.route == "A" and row.code != 0:
        raise HTTPException(409, "当前缺料。请补充素材后重新预检或转入 B 线。")
    checked_stock(db, item, row)
    row.route = data.route
    log_event(
        db,
        member,
        "track_a.routed",
        row.id,
        route=row.route,
        item_id=str(item_id),
        version=row.version,
    )
    return _view(db, row)
