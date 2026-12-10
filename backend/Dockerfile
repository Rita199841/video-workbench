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
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev
ENV PATH="/srv/backend/.venv/bin:$PATH"
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations

USER workbench
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
