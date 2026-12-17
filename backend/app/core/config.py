from functools import cached_property, lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 55432
    postgres_user: str = "workbench"
    postgres_password: SecretStr = SecretStr("workbench-local")
    postgres_db: str = "video_workbench"
    redis_url: str = "redis://127.0.0.1:56379/0"
    celery_result_backend: str = "redis://127.0.0.1:56379/1"
    web_origin: str | None = None
    creative_usd_cny_rate: str = ""
    storage_root: Path = Path(".run/storage")

    max_upload_mb: int = Field(default=2048, gt=0, le=1048576)
    max_mix_output_mb: int = Field(default=2048, gt=0, le=1048576)
    mix_output_width: Literal["1080", "2160"] = "1080"
    hypit_output_width: Literal["720", "1080", "2160"] = "720"

    @property
    def upload_bytes(self) -> int:
        return self.max_upload_mb * 1024**2

    @property
    def output_bytes(self) -> int:
        return self.max_mix_output_mb * 1024**2

    @cached_property
    def database_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @cached_property
    def storage_directory(self) -> Path:
        return (PROJECT_ROOT / self.storage_root).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
