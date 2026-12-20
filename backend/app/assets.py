"""Streamed local MP4 uploads. Final versions never share an object key with staging."""

import hashlib
import json
import math
import subprocess
from datetime import timedelta
from tempfile import NamedTemporaryFile, TemporaryFile
from typing import Annotated, BinaryIO, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.auth import DB, Account, active_session, log_event, membership, require_editor
from app.catalog_rules import Classification
from app.core.config import get_settings
from app.integrations.storage import LocalStorage
from app.integrations.tts_analytics.similarity import fingerprint, mark_similar
from app.media_response import PRIVATE, checked_copy, media_response
from app.models import Asset, AssetVersion, Member, Upload, now
from app.research import Source, register_source

router = APIRouter(tags=["assets"])
Scope = Literal["reference_only", "internal_original", "licensed_editable"]


def storage() -> LocalStorage:
    return LocalStorage(get_settings().storage_directory)


Store = Annotated[LocalStorage, Depends(storage)]


class StartUpload(Classification):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID
    name: str = Field(min_length=5, max_length=180, pattern=r"(?i)^[^/\\\x00-\x1f]+\.mp4$")
    size_bytes: int = Field(gt=0, strict=True)
    scope: Scope = "reference_only"
    reference_url: HttpUrl | None = None


class Ticket(BaseModel):
    id: UUID


class AssetView(Classification):
    id: UUID
    project_id: UUID
    version_id: UUID
    name: str
    scope: Scope
    reference_url: str | None
    duration_ms: int
    size_bytes: int
    sha256: str
    dhash: str | None = None
    similar_asset_ids: list[UUID] = Field(default_factory=list)


def asset_view(asset: Asset, version: AssetVersion) -> AssetView:
    return AssetView(
        id=asset.id,
        project_id=asset.project_id,
        version_id=version.id,
        product_code=asset.product_code,
        category_code=asset.category_code,
        name=asset.name,
        scope=asset.scope,
        reference_url=asset.reference_url,
        duration_ms=version.duration_ms,
        size_bytes=version.size_bytes,
        sha256=version.sha256,
        dhash=version.dhash,
    )


def check_upload_size(size: int) -> None:
    if size > get_settings().upload_bytes:
        raise HTTPException(413, f"上传文件超过 {get_settings().max_upload_mb} MiB。")


@router.post("/uploads", status_code=201)
def start(data: StartUpload, db: DB, account: Account) -> Ticket:
    member = membership(data.project_id, db, account)
    require_editor(member)
    check_upload_size(data.size_bytes)
    if data.scope == "reference_only" and not data.reference_url:
        raise HTTPException(422, "仅参考素材须登记来源链接。")
    if data.reference_url and (data.reference_url.username or data.reference_url.password):
        raise HTTPException(422, "来源链接不能包含登录凭据。")
    upload = Upload(
        project_id=data.project_id,
        creator_id=account.user_id,
        product_code=data.product_code,
        category_code=data.category_code,
        name=data.name,
        scope=data.scope,
        size_bytes=data.size_bytes,
        expires_at=now() + timedelta(hours=1),
        reference_url=str(data.reference_url) if data.reference_url else None,
    )
    db.add(upload)
    db.flush()
    return Ticket(id=upload.id)


def owned_ticket(upload_id: UUID, db: DB, account: Account) -> tuple[Upload, Member]:
    upload = db.scalar(
        select(Upload)
        .where(Upload.id == upload_id, Upload.creator_id == account.user_id)
        .with_for_update()
    )
    if not upload:
        raise HTTPException(404, "上传记录不存在。")
    member = membership(upload.project_id, db, account)
    require_editor(member)
    return upload, member


def ensure_open(db: DB, upload: Upload) -> None:
    if not db.scalar(select(Upload.id).where(Upload.id == upload.id, Upload.expires_at > now())):
        raise HTTPException(410, "上传已过期。")


def original_key(asset: Asset, version_id: UUID) -> str:
    return f"projects/{asset.project_id}/assets/{asset.id}/versions/{version_id}/original.mp4"


def staging(upload: Upload) -> str:
    return f"staging/{upload.id}/source.mp4"


@router.put(
    "/uploads/{upload_id}/content",
    status_code=204,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"video/mp4": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def transfer(
    upload_id: UUID, request: Request, db: DB, account: Account, store: Store
) -> None:
    if request.headers.get("content-type", "").split(";")[0] != "video/mp4":
        raise HTTPException(415, "仅接受 video/mp4。")

    # No connection or lock is held while the client sends the request body.
    def prepare() -> tuple[str, int]:
        ticket = db.get(Upload, upload_id)
        if not ticket or ticket.creator_id != account.user_id:
            raise HTTPException(404, "上传记录不存在。")
        member = membership(ticket.project_id, db, account)
        require_editor(member)
        ensure_open(db, ticket)
        result = account.digest, ticket.size_bytes
        db.rollback()
        return result

    session_digest, expected_size = await run_in_threadpool(prepare)
    check_upload_size(expected_size)
    digest = hashlib.sha256()
    with TemporaryFile() as temp:
        async for chunk in request.stream():
            if temp.tell() + len(chunk) > expected_size:
                raise HTTPException(413, "超过声明大小。")
            digest.update(chunk)
            await run_in_threadpool(temp.write, chunk)
        if temp.tell() != expected_size:
            raise HTTPException(422, "文件不完整。")

        def persist() -> None:
            active = active_session(db, session_digest)
            upload, _ = owned_ticket(upload_id, db, active)
            ensure_open(db, upload)
            if upload.sha256:
                if upload.sha256 != digest.hexdigest():
                    raise HTTPException(409, "文件内容已锁定。请重新申请上传。")
                return
            temp.seek(0)
            store.put(staging(upload), temp)
            upload.sha256 = digest.hexdigest()

        await run_in_threadpool(persist)


def verify_mp4(path: str) -> int:
    options = ["-v", "error", "-protocol_whitelist", "file", "-f", "mov"]
    try:
        probe = subprocess.run(
            [
                "ffprobe",
                *options,
                "-select_streams",
                "V:0",
                "-show_entries",
                "stream=width,height:format=duration",
                "-of",
                "json",
                path,
            ],
            check=True,
            capture_output=True,
            timeout=45,
        )
        info = json.loads(probe.stdout)
        duration = float(info["format"]["duration"])
        video = info["streams"][0]
        if not 0 < duration <= 300 or not 0 < video["width"] * video["height"] <= 4096 * 2160:
            raise ValueError
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-xerror",
                *options,
                "-threads",
                "2",
                "-i",
                path,
                "-map",
                "0:V:0",
                "-f",
                "null",
                "-",
            ],
            check=True,
            stderr=subprocess.DEVNULL,
            timeout=900,
        )
        return math.ceil(duration * 1000)
    except FileNotFoundError as exc:
        raise HTTPException(503, "缺少媒体校验工具。") from exc
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(422, "MP4 视频不可解码或超出规格。") from exc


@router.post("/uploads/{upload_id}/complete")
def complete(
    upload_id: UUID, db: DB, account: Account, store: Store, background: BackgroundTasks
) -> AssetView:
    upload, member = owned_ticket(upload_id, db, account)
    previous = db.scalar(select(AssetVersion).where(AssetVersion.upload_id == upload.id))
    if previous:
        return asset_view(db.get_one(Asset, previous.asset_id), previous)
    ensure_open(db, upload)
    check_upload_size(upload.size_bytes)
    if not upload.sha256:
        raise HTTPException(409, "请先上传文件内容。")

    asset = Asset(
        id=uuid4(),
        project_id=upload.project_id,
        creator_id=account.user_id,
        scope=upload.scope,
        product_code=upload.product_code,
        category_code=upload.category_code,
        name=upload.name,
        reference_url=upload.reference_url,
    )
    version_id = uuid4()
    reference = None
    if asset.scope == "reference_only":
        try:
            reference = Source(source_url=asset.reference_url, asset_version_id=version_id)
        except ValidationError as exc:
            raise HTTPException(422, "参考来源无效。请检查链接后重新申请上传。") from exc
    key = original_key(asset, version_id)
    with NamedTemporaryFile(suffix=".mp4") as temp:
        try:
            checked_copy(store, staging(upload), upload.size_bytes, upload.sha256, temp)
        except FileNotFoundError as exc:
            raise HTTPException(409, "暂存文件已失效。请重新上传。") from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(409, "暂存文件校验失败。") from exc
        temp.seek(0)
        if temp.read(8)[4:] != b"ftyp":
            raise HTTPException(422, "文件缺少 MP4 标识。")
        duration_ms = verify_mp4(temp.name)
        dhash = fingerprint(temp.name)
        temp.seek(0)
        store.put(key, temp)
    try:
        checked_copy(store, key, upload.size_bytes, upload.sha256)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "最终文件校验失败。") from exc
    version = AssetVersion(
        id=version_id,
        upload_id=upload.id,
        asset_id=asset.id,
        storage_key=key,
        dhash=dhash,
        duration_ms=duration_ms,
        size_bytes=upload.size_bytes,
        sha256=upload.sha256,
    )
    db.add(asset)
    db.flush()
    db.add(version)
    if reference:
        db.flush()
        register_source(reference, db, member)
    log_event(db, member, "asset.stored", version.id, scope=asset.scope)
    background.add_task(store.delete, staging(upload))
    return asset_view(asset, version)


@router.get("/assets")
def list_assets(
    project_id: UUID,
    db: DB,
    account: Account,
    product_code: str | None = None,
    category_code: str | None = None,
) -> list[AssetView]:
    membership(project_id, db, account)
    rows = db.execute(
        select(Asset, AssetVersion)
        .join(AssetVersion)
        .where(
            Asset.project_id == project_id,
            True if product_code is None else Asset.product_code == product_code,
            True if category_code is None else Asset.category_code == category_code,
        )
        .order_by(AssetVersion.created_at.desc())
    )
    return mark_similar([asset_view(asset, version) for asset, version in rows])


@router.get("/assets/{asset_id}")
def detail(asset_id: UUID, db: DB, account: Account) -> AssetView:
    asset = db.get(Asset, asset_id)
    if not asset:
        raise HTTPException(404, "素材不可访问。")
    membership(asset.project_id, db, account)
    version = db.scalars(
        select(AssetVersion)
        .where(AssetVersion.asset_id == asset_id)
        .order_by(AssetVersion.created_at.desc())
    ).first()
    if not version:
        raise HTTPException(404, "未找到素材版本。")
    return asset_view(asset, version)


def preview_denied() -> HTTPException:
    return HTTPException(404, "素材版本不可访问。", headers=PRIVATE)


def preview_version(db: DB, version_id: UUID) -> tuple[Asset, AssetVersion]:
    version = db.get(AssetVersion, version_id)
    if not version or not 0 < version.size_bytes <= get_settings().upload_bytes:
        raise preview_denied()
    asset = db.get(Asset, version.asset_id)
    if not asset or version.storage_key != original_key(asset, version.id):
        raise preview_denied()
    return asset, version


def copy_original(store: Store, version: AssetVersion, target: BinaryIO) -> None:
    check_upload_size(version.size_bytes)
    try:
        checked_copy(store, version.storage_key, version.size_bytes, version.sha256, target)
    except (OSError, ValueError, RuntimeError):
        raise preview_denied() from None


def proxy_key(version: AssetVersion) -> str:
    return version.storage_key.removesuffix("original.mp4") + "proxy-720p.mp4"


def preview_target(version: AssetVersion) -> tuple[str, int, str]:
    proxy = version.proxy_720
    if proxy is None:
        return version.storage_key, version.size_bytes, version.sha256
    if (
        not isinstance(proxy, dict)
        or proxy.get("key") != proxy_key(version)
        or type(proxy.get("size")) is not int
        or not 0 < proxy["size"] <= get_settings().upload_bytes
        or not isinstance(proxy.get("sha256"), str)
        or len(proxy["sha256"]) != 64
    ):
        raise preview_denied()
    return proxy["key"], proxy["size"], proxy["sha256"]


def web_preview(request: Request, store: Store, version: AssetVersion) -> Response:
    def write(target: BinaryIO):
        try:
            checked_copy(store, *preview_target(version), target)
        except (OSError, ValueError, RuntimeError):
            raise preview_denied() from None

    return media_response(request, write)


@router.get("/asset-versions/{version_id}/content", response_class=Response)
def content(
    version_id: UUID,
    db: DB,
    account: Account,
    store: Store,
    request: Request,
    preview: bool = False,
) -> Response:
    asset, version = preview_version(db, version_id)
    membership(asset.project_id, db, account)
    if preview:
        return web_preview(request, store, version)
    return media_response(
        request, lambda out: copy_original(store, version, out), disposition="attachment"
    )
