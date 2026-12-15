"""Prepare a private filesystem for the API and worker. Never migrate existing assets."""

import argparse
import os
import secrets
from io import BytesIO
from typing import Literal

from app.core.config import get_settings
from app.integrations.media_signing import MediaSettings
from app.integrations.storage import LocalStorage


def prepare(action: Literal["init", "check"]) -> None:
    root = get_settings().storage_directory
    config = MediaSettings()
    if action == "init":
        if config.track_b_media_signing_key is None:
            path = config.key_path
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass  # Never rotate an existing key, including an invalid one.
            else:
                with os.fdopen(fd, "w", encoding="ascii") as out:
                    out.write(secrets.token_hex(32) + "\n")
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not root.is_dir() or root.stat().st_mode & 0o022 or not config.signing_key():
        raise ValueError("素材目录或签名密钥缺失。")

    store = LocalStorage(root)
    name = f".probe-{secrets.token_hex(16)}"
    payload = secrets.token_bytes(32)
    store.put(name, BytesIO(payload))
    try:
        with store.open(name) as source:
            if source.read() != payload:
                raise ValueError("素材读写自检失败。")
    finally:
        store.delete(name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "check"))
    try:
        prepare(parser.parse_args().action)
    except (ValueError, OSError, RuntimeError):
        raise SystemExit("自检失败。请检查素材目录权限和独立签名密钥配置。") from None
    print(f"素材目录 {get_settings().storage_directory} 读写及签名密钥检查通过。")
