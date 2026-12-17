"""Session authentication and per-request database transaction."""

import argparse
import hashlib
import secrets
from collections.abc import Iterator
from datetime import timedelta
from functools import lru_cache
from getpass import getpass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.database import make_engine
from app.models import AuditEvent, LoginSession, Member, User, now

router = APIRouter(prefix="/auth", tags=["auth"])
engine = lru_cache(maxsize=1)(make_engine)


def transaction() -> Iterator[Session]:
    with Session(engine()) as db:
        yield db
        db.commit()


DB = Annotated[Session, Depends(transaction, scope="function")]
Username = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{1,64}$")]


class Credentials(BaseModel):
    username: Username
    password: SecretStr


class Profile(BaseModel):
    id: UUID
    username: str


class AccessToken(BaseModel):
    access_token: str
    token_type: str = "bearer"


def password_digest(password: str, salt: str) -> str:
    value = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=3, maxmem=64 << 20
    )
    return salt + ":" + value.hex()


def make_user(username: str, password: str) -> User:
    if not 12 <= len(password) <= 256:
        raise ValueError("密码长度须为 12 至 256 个字符。")
    return User(username=username, password_hash=password_digest(password, secrets.token_hex(16)))


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def unauthorized() -> HTTPException:
    return HTTPException(401, "登录信息无效或会话已失效。", headers={"WWW-Authenticate": "Bearer"})


@router.post("/login")
def login(data: Credentials, db: DB, response: Response) -> AccessToken:
    # Serialize issuing and revoking sessions for the same account.
    user = db.scalar(
        select(User).where(User.username == data.username, User.active).with_for_update()
    )
    password = data.password.get_secret_value()
    if len(password) > 256:
        raise unauthorized()
    salt = user.password_hash.split(":")[0] if user else "00" * 16
    digest = password_digest(password, salt)
    if user is None or not secrets.compare_digest(digest, user.password_hash):
        raise unauthorized()
    token = secrets.token_urlsafe(32)
    db.add(
        LoginSession(
            digest=token_digest(token), user_id=user.id, expires_at=now() + timedelta(hours=8)
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return AccessToken(access_token=token)


def current_session(
    db: DB,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))],
) -> LoginSession:
    if not bearer:
        raise unauthorized()
    return active_session(db, token_digest(bearer.credentials))


def active_session(db: Session, digest: str) -> LoginSession:
    session = db.scalar(
        select(LoginSession)
        .join(User)
        .where(
            LoginSession.digest == digest,
            LoginSession.expires_at > now(),
            User.active,
        )
    )
    if session is None:
        raise unauthorized()
    return session


Account = Annotated[LoginSession, Depends(current_session)]


@router.get("/me", response_model=Profile)
def me(db: DB, account: Account) -> User:
    return db.get_one(User, account.user_id)


@router.post("/logout", status_code=204)
def logout(db: DB, account: Account) -> None:
    db.delete(account)


def membership(project_id: UUID, db: DB, account: Account) -> Member:
    member = db.get(Member, (project_id, account.user_id))
    if not member:
        raise HTTPException(404, "项目不存在或不可访问。")
    return member


Access = Annotated[Member, Depends(membership)]


def require_admin(member: Member) -> None:
    if member.role != "admin":
        raise HTTPException(403, "需要项目管理员权限。")


def require_editor(member: Member) -> None:
    if member.role not in {"editor", "admin"}:
        raise HTTPException(403, "需要项目编辑权限。")


def log_event(
    db: Session,
    member: Member,
    action: str,
    target_id: UUID,
    *,
    request_key: str | None = None,
    **details,
) -> None:
    db.add(
        AuditEvent(
            actor_id=member.user_id,
            project_id=member.project_id,
            action=action,
            target_id=target_id,
            request_key=request_key,
            details=details,
        )
    )


def revoke_sessions(db: Session, username: str, *, disable: bool = False) -> int:
    """Host administrator operation, never exposed to project-level roles."""
    user = db.scalar(select(User).filter_by(username=username).with_for_update())
    if user is None:
        raise ValueError("账号不存在。")
    if disable:
        user.active = False
    # Both bearer authentication and signed preview URLs require a live session digest.
    result = db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    return result.rowcount


def main() -> None:
    parser = argparse.ArgumentParser(description="通过管理终端管理工作台账号。默认创建账号")
    parser.add_argument("username")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--disable", action="store_true", help="停用账号并吊销所有会话")
    group.add_argument("--revoke-sessions", action="store_true", help="吊销所有会话。保留账号状态")
    args = parser.parse_args()
    if args.disable or args.revoke_sessions:
        try:
            with Session(engine()) as db, db.begin():
                count = revoke_sessions(db, args.username, disable=args.disable)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"{args.username} 已清除 {count} 个会话。" + ("账号已停用。" if args.disable else ""))
        return
    password = getpass("密码至少 12 个字符: ")
    if password != getpass("再次输入密码: "):
        raise SystemExit("两次密码不一致。")
    data = Credentials(username=args.username, password=password)
    with Session(engine()) as db, db.begin():
        if db.scalar(select(User).where(User.username == data.username)):
            raise SystemExit("账号已存在。")
        db.add(make_user(data.username, password))


if __name__ == "__main__":
    main()
