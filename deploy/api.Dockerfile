# The API, the worker, the admin command and the migrations, in one image.
# Built from the repository root: docker build -f deploy/api.Dockerfile .
FROM python:3.12-slim

# The same uv as CI, pinned so a new one cannot change how the lock file is read.
COPY --from=ghcr.io/astral-sh/uv:0.10.4 /uv /bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
# Dependencies first, exactly as locked, so that a change to the code does not install them again.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY graph_task_factory ./graph_task_factory
COPY alembic ./alembic
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

# Not root: nothing here needs to be. /data is where the builder keeps graphs: made here and
# given to that account, so that a volume mounted on it starts out writable by it and by no one else.
RUN useradd --system --uid 10001 --no-create-home gtf \
    && mkdir /data && chown gtf /data && chmod 700 /data
USER gtf

EXPOSE 8000
CMD ["uvicorn", "--factory", "graph_task_factory.server.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
