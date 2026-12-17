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
    export WEB_ORIGIN="${WEB_ORIGIN:-http://127.0.0.1:3000}"
    exec uv run --directory backend --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
    ;;
  worker|worker-ai)
    exec uv run --directory backend --locked celery -A app.workers.celery_app:celery_app worker -Q video-workbench --concurrency=2 --hostname='ai@%h' --loglevel=INFO
    ;;
  worker-mix)
    exec uv run --directory backend --locked celery -A app.workers.celery_app:celery_app worker -Q track_a_mix --concurrency=1 --hostname='mix@%h' --loglevel=INFO
    ;;
  beat)
    mkdir -p .run
    exec uv run --directory backend --locked celery -A app.workers.celery_app:celery_app beat -s "$PWD/.run/beat" --loglevel=INFO
    ;;
  render-worker)
    exec uv run --directory backend --locked celery -A app.workers.celery_app:celery_app worker \
      -Q hypit_render --pool=solo --concurrency=1 --hostname='hypit@%h' --loglevel=INFO
    ;;
  web)
    export VIDEO_TOOLS_API_ORIGIN="${VIDEO_TOOLS_API_ORIGIN:-http://127.0.0.1:8000}"
    exec pnpm --dir apps/web dev --hostname 127.0.0.1
    ;;
  *)
    printf 'Usage: %s {infra|migrate|api|worker-ai|worker-mix|beat|render-worker|web}\n' "$0" >&2
    exit 2
    ;;
esac
