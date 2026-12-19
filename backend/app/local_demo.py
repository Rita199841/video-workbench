"""Optional macOS demo entry point. Never imported by the normal ASGI application."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from app.auth import DB, AccessToken, Credentials, login
from app.core.config import PROJECT_ROOT, get_settings
from app.integrations.video_analysis import ModelSettings

WEB = "http://127.0.0.1:3010"
HOST = "127.0.0.1:8010"
router = APIRouter()


class DemoEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["admin", "viewer"]


def enabled() -> bool:
    config = get_settings()
    model = ModelSettings()
    return (
        sys.platform == "darwin"
        and os.getenv("SUNSORT_LOCAL_ENTRY") == "1"
        and config.postgres_host == "127.0.0.1"
        and config.postgres_db == "sunsort"
        and config.postgres_port == 55433
        and config.web_origin == WEB
        and not config.draftpilot_probe_slots_json
        and config.draftpilot_devices_json.get_secret_value().strip() in ("", "[]")
        and not model.swanyo_api_key.get_secret_value()
        and (not model.swanyo_api_key_file or os.getenv("SUNSORT_SWANYO_ENTRY") == "1")
    )


def same_local_user(port: int) -> bool:
    # Match the client end of this exact socket, never the API's own connection.
    try:
        peer = subprocess.run(
            [
                "/usr/sbin/lsof",
                "-nP",
                "-a",
                "-u",
                str(os.getuid()),
                f"-iTCP@{HOST}",
                "-sTCP:ESTABLISHED",
                "-Fn",
            ],
            capture_output=True,
            timeout=3,
            check=True,
            text=True,
            env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return f"n127.0.0.1:{port}->{HOST}" in peer.stdout.splitlines()


def credentials(role: str) -> Credentials:
    name = {"admin": "demo_admin", "viewer": "demo_viewer"}[role]
    file = Path(os.getenv("SUNSORT_ACCOUNTS_FILE") or PROJECT_ROOT / ".run/secrets/accounts.json")
    try:
        if file.resolve().is_relative_to(get_settings().storage_directory):
            raise ValueError
        fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_size > 4096
            ):
                raise ValueError
            value = json.loads(stream.read(4097))[name]
        return Credentials(username=name, password=value)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        raise HTTPException(503, "请检查本机演示账号配置。") from None


@router.post("/api/v1/demo/enter", include_in_schema=False)
def enter(request: Request, response: Response, data: DemoEntry, db: DB) -> AccessToken:
    if (
        not enabled()
        or request.client is None
        or request.client.host != "127.0.0.1"
        or request.headers.get("host") != HOST
        or request.headers.get("origin") != WEB
        or request.headers.get("sec-fetch-site") not in ("same-site", "same-origin")
        or request.headers.get("content-type") != "application/json"
        or not same_local_user(request.client.port)
    ):
        raise HTTPException(403, "仅限本机演示用户。")
    return login(credentials(data.role), db, response)


def main() -> None:
    if not enabled():
        raise SystemExit("仅支持明确启用的 macOS 本机演示环境。请核对配置或使用标准登录。")
    from app.main import app

    app.include_router(router)
    uvicorn.run(app, host="127.0.0.1", port=8010, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
