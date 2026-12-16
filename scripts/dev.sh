#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

case "${1:-}" in
  infra)
    exec docker compose --env-file .env -f infra/compose.yaml up -d --wait postgres redis
    ;;
  migrate)
    exec uv run --directory backend --locked alembic upgrade head
    ;;
  api)
    exec uv run --directory backend --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
    ;;
  worker)
    exec uv run --directory backend --locked celery -A app.workers.celery_app:celery_app worker --concurrency=1 --loglevel=INFO
    ;;
  render-worker)
    exec uv run --directory backend --locked celery -A app.workers.celery_app:celery_app worker \
      -Q hypit_render --pool=solo --concurrency=1 --hostname='hypit@%h' --loglevel=INFO
    ;;
  web)
    exec pnpm --dir apps/web dev --hostname 127.0.0.1
    ;;
  *)
    printf 'Usage: %s {infra|migrate|api|worker|render-worker|web}\n' "$0" >&2
    exit 2
    ;;
esac
