"""Project catalogs and version-bound script references for production."""

import csv
import io
import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.auth import DB, Access, Account, log_event, membership, require_editor
from app.catalog_rules import Category, Classification, Product
from app.models import (
    AnalysisRun,
    Asset,
    Project,
    ResearchItem,
    ScriptVersion,
    StoryboardRun,
    TrackARun,
)
from app.projects import Label, checked_pack
from app.research import Limit, Offset, StrictInput

router = APIRouter(tags=["asset library"])


class Catalog(StrictInput):
    product_catalog: dict[Product, Label] = Field(default_factory=dict)
    category_catalog: dict[Category, dict[str, str]] = Field(default_factory=dict)
    category_fallback_map: dict[Category, list[Category]] = Field(default_factory=dict)


class CatalogImport(StrictInput):
    category_map_csv: str = Field(min_length=1, max_length=100000)
    product_catalog: dict[Product, Label] = Field(default_factory=dict)
    category_fallback_map: dict[Category, list[Category]] = Field(default_factory=dict)


def read_catalog(p):
    return Catalog.model_validate(
        {k: p.pack_config[k] for k in Catalog.model_fields if k in p.pack_config}
    )


@router.get("/projects/{project_id}/asset-catalog")
def catalog(db: DB, member: Access) -> Catalog:
    return read_catalog(db.get_one(Project, member.project_id))


@router.post("/projects/{project_id}/asset-catalog/import")
def import_catalog(data: CatalogImport, db: DB, member: Access) -> Catalog:
    require_editor(member)
    p = db.get_one(Project, member.project_id, with_for_update=True)
    cfg = read_catalog(p)
    try:
        reader = csv.DictReader(io.StringIO(data.category_map_csv.lstrip("\ufeff")), strict=True)
        if reader.fieldnames != ["category_cn", "category_code", "scope", "notes"]:
            raise ValueError
        seen = set()
        for row in reader:
            if None in row or any(v is None for v in row.values()):
                raise ValueError
            code = row.pop("category_code").strip()
            if code in seen:
                raise ValueError
            seen.add(code)
            cfg.category_catalog[code] = {key: v.strip() for key, v in row.items()}
        if not seen:
            raise ValueError
        cfg.product_catalog.update(data.product_catalog)
        cfg.category_fallback_map.update(data.category_fallback_map)
        p.pack_config = checked_pack({**p.pack_config, **cfg.model_dump()})
    except (ValueError, csv.Error) as exc:
        raise HTTPException(422, "分类表头、分类代码、适用范围或替代链无效。") from exc
    log_event(db, member, "catalog.imported", p.id, categories=len(seen))
    return cfg


@router.patch("/assets/{asset_id}/classification")
def classify(asset_id: UUID, data: Classification, db: DB, account: Account) -> Classification:
    row = db.get(Asset, asset_id)
    if not row:
        raise HTTPException(404, "素材不存在。")
    member = membership(row.project_id, db, account)
    require_editor(member)
    row.product_code, row.category_code = data.product_code, data.category_code
    log_event(db, member, "asset.classified", row.id, **data.model_dump())
    return data


class Group(BaseModel):
    product_code: str
    total: int
    categories: dict[str, int]


@router.get("/assets/summary")
def summary(
    db: DB,
    member: Access,
    product_code: Product | None = None,
    category_code: Category | None = None,
) -> list[Group]:
    stmt = select(Asset.product_code, Asset.category_code, func.count()).where(
        Asset.project_id == member.project_id
    )
    if product_code:
        stmt = stmt.where(Asset.product_code == product_code)
    if category_code:
        stmt = stmt.where(Asset.category_code == category_code)
    groups = {}
    for code, category, count in db.execute(
        stmt.group_by(Asset.product_code, Asset.category_code).order_by(
            Asset.product_code, Asset.category_code
        )
    ):
        group = groups.setdefault(code, Group(product_code=code, total=0, categories={}))
        group.categories[category or "unclassified"] = count
        group.total += count
    return list(groups.values())


Source = Literal["analysis", "storyboard", "track_a"]


class Script(BaseModel):
    source: Source
    research_item_id: UUID
    run_id: UUID
    asset_version_id: UUID
    script_version_id: UUID | None = None
    version: int | None = None
    content: list | dict


class Library(BaseModel):
    total: int
    items: list[Script]


@router.get("/assets/scripts")
def scripts(
    db: DB,
    member: Access,
    source: Source | None = None,
    search: str = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> Library:
    pid = member.project_id
    results = []

    def collect(stamp, row):
        if (
            not search
            or search.casefold() in json.dumps(row.content, ensure_ascii=False).casefold()
        ):
            results.append((stamp, row))

    if source in (None, "track_a"):
        for run in db.scalars(
            select(TrackARun)
            .join(ResearchItem)
            .where(ResearchItem.project_id == pid, TrackARun.route.is_not(None))
        ):
            collect(
                run.created_at,
                Script(
                    source="track_a",
                    run_id=run.id,
                    asset_version_id=run.asset_version_id,
                    research_item_id=run.item_id,
                    version=run.version,
                    content=run.segments,
                ),
            )
    if source in (None, "analysis"):
        for run in db.scalars(
            select(AnalysisRun).where(
                AnalysisRun.project_id == pid,
                AnalysisRun.status == "confirmed",
                AnalysisRun.confirmed_by.is_not(None),
                AnalysisRun.confirmed_at.is_not(None),
            )
        ):
            if run.confirmed_report:
                collect(
                    run.created_at,
                    Script(
                        source="analysis",
                        run_id=run.id,
                        asset_version_id=run.asset_version_id,
                        research_item_id=run.item_id,
                        content=run.confirmed_report,
                    ),
                )
    if source in (None, "storyboard"):
        latest = (
            select(func.max(ScriptVersion.version))
            .where(ScriptVersion.run_id == StoryboardRun.id)
            .correlate(StoryboardRun)
            .scalar_subquery()
        )
        for script, run, analysis in db.execute(
            select(ScriptVersion, StoryboardRun, AnalysisRun)
            .join_from(ScriptVersion, StoryboardRun)
            .join_from(StoryboardRun, AnalysisRun)
            .where(
                StoryboardRun.project_id == pid,
                AnalysisRun.project_id == pid,
                StoryboardRun.status == "confirmed",
                StoryboardRun.confirmed_by.is_not(None),
                StoryboardRun.confirmed_at.is_not(None),
                ScriptVersion.version == latest,
            )
        ):
            if not script.issues:
                collect(
                    script.created_at,
                    Script(
                        source="storyboard",
                        run_id=run.id,
                        research_item_id=analysis.item_id,
                        asset_version_id=analysis.asset_version_id,
                        script_version_id=script.id,
                        version=script.version,
                        content=script.shots,
                    ),
                )
    results.sort(key=lambda r: (r[0], r[1].run_id), reverse=True)
    return Library(total=len(results), items=[r for _, r in results[offset : offset + limit]])
