"""Short-lived project previews. These URLs never authorize an edit or model submission."""

import hmac
import re
from datetime import UTC
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select

from app import assets
from app.auth import DB, Account, log_event, membership
from app.integrations.media_signing import MediaSettings
from app.media_response import PRIVATE
from app.models import AssetVersion, LoginSession, Member, User, now

router = APIRouter(prefix="/asset-versions/{version_id}", tags=["assets"])
TTL = 300


class PreviewAccess(BaseModel):
    url: str | None
    proxy: bool = False
    expires_in: int
    sha256: str
    size_bytes: int


def _sign(key: bytes, version: AssetVersion, digest: str, expiry: int) -> str:
    # The server-owned key includes project, asset and version. Never expose the session digest.
    media_key, size, sha = assets.preview_target(version)
    message = f"preview:v1\n{media_key}\n{sha}\n{size}\n{digest}\n{expiry}"
    return hmac.digest(key, message.encode(), "sha256").hex()


@router.get("/access")
def issue_preview(version_id: UUID, db: DB, account: Account, response: Response) -> PreviewAccess:
    """Return a same-API preview path, or null for legacy authenticated downloads."""
    asset, version = assets.preview_version(db, version_id)
    member = membership(asset.project_id, db, account)
    response.headers.update(PRIVATE)
    try:
        key = MediaSettings().signing_key()
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(503, "素材签名配置异常。", headers=PRIVATE) from None
    _, size, sha = assets.preview_target(version)
    access = PreviewAccess(
        url=None, expires_in=0, sha256=sha, size_bytes=size, proxy=version.proxy_720 is not None
    )
    if key is None:
        return access

    issued = int(now().timestamp())
    session_end = account.expires_at
    if session_end.tzinfo is None:  # SQLite returns naive UTC timestamps.
        session_end = session_end.replace(tzinfo=UTC)
    expiry = min(issued + TTL, int(session_end.timestamp()))
    if expiry <= issued:
        raise HTTPException(401, "请重新登录。", headers=PRIVATE)
    signature = _sign(key, version, account.digest, expiry)
    access.url = (
        f"/api/v1/asset-versions/{version.id}/media"
        f"?uid={account.user_id.hex}&exp={expiry}&sig={signature}"
    )
    access.expires_in = expiry - issued
    log_event(db, member, "asset.preview_signed", version.id, expires_in=access.expires_in)
    return access


@router.api_route("/media", methods=["GET", "HEAD"], include_in_schema=False)
def read_preview(version_id: UUID, request: Request, db: DB, store: assets.Store) -> Response:
    # Validate the raw parameters here. Never echo an invalid signature in a 422 body.
    params = request.query_params
    uid, exp, sig = (params.get(field, "") for field in ("uid", "exp", "sig"))
    instant = now()
    current = int(instant.timestamp())
    if (
        len(params.multi_items()) != 3
        or not re.fullmatch("[0-9a-f]{32}", uid)
        or not re.fullmatch("[0-9]{10}", exp)
        or not current < int(exp) <= current + TTL
        or not re.fullmatch("[0-9a-f]{64}", sig)
    ):
        raise assets.preview_denied()

    try:
        key = MediaSettings().signing_key()
    except (OSError, ValueError, RuntimeError):
        raise assets.preview_denied() from None
    if not key:
        raise assets.preview_denied()

    asset, version = assets.preview_version(db, version_id)
    # A logout, disabled account or removed project membership invalidates the link.
    digests = db.scalars(
        select(LoginSession.digest)
        .join(User, User.id == LoginSession.user_id)
        .join(Member, Member.user_id == User.id)
        .where(
            User.id == UUID(hex=uid),
            User.active,
            Member.project_id == asset.project_id,
            LoginSession.expires_at > instant,
        )
    )
    if not any(hmac.compare_digest(_sign(key, version, d, int(exp)), sig) for d in digests):
        raise assets.preview_denied()
    return assets.web_preview(request, store, version)
