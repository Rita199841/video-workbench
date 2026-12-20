from functools import cached_property, lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class PlannerModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    provider: Literal["openai"]
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    reserve_cents: int = Field(ge=1, le=10**9)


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
    orchestrator_models: dict[str, PlannerModel] = Field(default_factory=dict)
    orchestrator_api_key: SecretStr = Field(default=SecretStr(""), repr=False, exclude=True)
    draftpilot_probe_slots_json: SecretStr | None = Field(default=None, repr=False, exclude=True)
    draftpilot_devices_json: SecretStr = Field(default=SecretStr("[]"), repr=False, exclude=True)
    sorftime_mcp_url_file: str = Field(default="", repr=False, exclude=True)
    sorftime_mcp_url: SecretStr = Field(default=SecretStr(""), repr=False, exclude=True)
    sorftime_mcp_authorization: SecretStr = Field(default=SecretStr(""), repr=False, exclude=True)
    storage_root: Path = Path(".run/storage")

    tokfetch_max_mb: int = Field(default=500, ge=1, le=2048)
    tokfetch_max_seconds: int = Field(default=900, ge=1, le=3600)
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
