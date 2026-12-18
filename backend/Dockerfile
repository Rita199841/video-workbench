FROM ghcr.io/astral-sh/uv:0.13.14 AS uv
FROM python:3.13.18-slim-trixie
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /srv/backend

COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update \
    && apt-get install --no-install-recommends -y ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 workbench \
    && install -d -o workbench -g workbench /srv/storage
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --locked --no-dev
ENV PATH="/srv/backend/.venv/bin:$PATH"
COPY backend/app ./app
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY skills/ /srv/skills/

USER workbench
RUN python -c "from app.harness.registry import verify_builtin_skills; print(verify_builtin_skills())"
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
