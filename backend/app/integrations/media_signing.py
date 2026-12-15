"""Shared signing credentials for short-lived project previews."""

import logging
import os
import stat
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.config import PROJECT_ROOT, get_settings


class MediaSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", extra="ignore", hide_input_in_errors=True
    )
    track_b_media_signing_key: SecretStr | None = None
    track_b_media_signing_key_file: Path = Path(".run/secrets/media-signing.key")
    swanyo_api_key: SecretStr = SecretStr("")

    @property
    def key_path(self) -> Path:
        path = PROJECT_ROOT / self.track_b_media_signing_key_file
        if path.is_symlink() or path.resolve().is_relative_to(get_settings().storage_directory):
            raise ValueError("签名密钥必须是素材目录以外的独立文件。")
        return path

    def signing_key(self) -> bytes | None:
        if self.track_b_media_signing_key is not None:
            value = self.track_b_media_signing_key.get_secret_value().strip()
        else:
            try:
                fd = os.open(self.key_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                return None
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 1024:
                    raise ValueError("签名密钥需为仅所有者可读的独立小文件。")
                value = stream.read(1025).decode("ascii").strip()
        if len(value) < 32 or value == self.swanyo_api_key.get_secret_value().strip():
            raise ValueError("请使用至少 32 个字符的独立随机签名密钥。")
        return value.encode()


class RedactMediaQuery(logging.Filter):
    """Uvicorn access arguments are (client, method, path with query, version, status)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path, _, _ = args[2].partition("?")
            record.args = (*args[:2], path, *args[3:])
        return True


def protect_access_log() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, RedactMediaQuery) for item in logger.filters):
        logger.addFilter(RedactMediaQuery())
