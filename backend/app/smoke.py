import argparse
import json
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from redis import Redis
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import make_engine
from app.harness.registry import registered_skills
from app.workers.celery_app import celery_app
from app.workers.tasks import echo

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def check_database() -> None:
    migrations = ScriptDirectory.from_config(Config(BACKEND_ROOT / "alembic.ini"))
    engine = make_engine()
    try:
        with engine.connect() as connection:
            if connection.scalar(text("SELECT 1")) != 1:
                raise RuntimeError("PostgreSQL did not return the expected smoke result")
            version = connection.scalar(text("SHOW server_version"))
            heads = MigrationContext.configure(connection).get_current_heads()
        if set(heads) != set(migrations.get_heads()):
            raise RuntimeError(
                f"Migration heads differ: database={heads}, code={migrations.get_heads()}"
            )
    finally:
        engine.dispose()
    print(f"PostgreSQL {version}: query and migration {', '.join(heads)} OK")


def check_queue() -> None:
    settings = get_settings()
    for label, url in (
        ("broker", settings.redis_url),
        ("result backend", settings.celery_result_backend),
    ):
        with Redis.from_url(url, socket_connect_timeout=5, socket_timeout=5) as redis:
            if not redis.ping():
                raise RuntimeError(f"Redis {label} did not reply to PING")
    print("Redis broker and result backend: PING OK")

    if celery_app.conf.task_always_eager:
        raise RuntimeError("The smoke check requires a real worker and broker")
    value = f"smoke-{uuid4().hex}"
    for queue in ("video-workbench", "track_a_mix"):
        result = echo.apply_async(args=(value,), queue=queue, retry=False)
        if result.get(timeout=20) != value:
            raise RuntimeError(f"Celery round trip failed on {queue}")
        result.forget()
        print(f"Celery task {result.id}: {queue} round trip OK")


def check_http(api_url: str, web_url: str) -> None:
    with urlopen(f"{api_url.rstrip('/')}/api/v1/health", timeout=5) as response:
        health = json.load(response)
    if health != {"status": "ok", "service": "video-workbench-api"}:
        raise RuntimeError("Unexpected API health payload")
    print("FastAPI liveness: HTTP 200 with expected payload")

    with urlopen(f"{web_url.rstrip('/')}/", timeout=10) as response:
        html = response.read().decode("utf-8")
    if 'data-api-status="ok"' not in html:
        raise RuntimeError("Next.js did not report a successful API call")
    print("Next.js: homepage rendered with a successful server-side API call")


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate the running workbench stack.")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--web-url", default="http://127.0.0.1:3000")
    args = parser.parse_args()
    check_http(args.api_url, args.web_url)
    required = {
        "video-analysis",
        "script-storyboard",
        "hypit-viral-clone",
        "title-rewrite",
        "track-a-decode",
    }
    missing = required.difference(registered_skills())
    if missing:
        raise RuntimeError(f"Missing packaged skills: {sorted(missing)}")
    print("Built-in Skill packages and schema pointers OK")
    check_database()
    check_queue()


if __name__ == "__main__":
    main()
