# syntax=docker/dockerfile:1.7
# Shared image for the DataSentinel API, Celery worker and Celery beat.
FROM ghcr.io/astral-sh/uv:0.12.23 AS uv
FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_CACHE_DIR=/tmp/uv-cache \
    PATH="/app/.venv/bin:$PATH"

RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --create-home --home-dir /home/app app
WORKDIR /app
COPY --from=uv /uv /uvx /bin/

# Install dependencies first for better layer caching.
COPY pyproject.toml uv.lock .python-version ./
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/worker/pyproject.toml apps/worker/pyproject.toml
COPY packages/domain/pyproject.toml packages/domain/pyproject.toml
COPY packages/application/pyproject.toml packages/application/pyproject.toml
COPY packages/contracts/pyproject.toml packages/contracts/pyproject.toml
COPY packages/engine/pyproject.toml packages/engine/pyproject.toml
COPY packages/profiler/pyproject.toml packages/profiler/pyproject.toml
COPY packages/anomaly/pyproject.toml packages/anomaly/pyproject.toml
COPY packages/persistence/pyproject.toml packages/persistence/pyproject.toml
COPY packages/observability/pyproject.toml packages/observability/pyproject.toml
COPY packages/outbound/pyproject.toml packages/outbound/pyproject.toml
COPY packages/sdk/pyproject.toml packages/sdk/pyproject.toml
COPY packages/connectors/base/pyproject.toml packages/connectors/base/pyproject.toml
COPY packages/connectors/postgres/pyproject.toml packages/connectors/postgres/pyproject.toml
COPY packages/connectors/mysql/pyproject.toml packages/connectors/mysql/pyproject.toml
COPY packages/connectors/duckdb/pyproject.toml packages/connectors/duckdb/pyproject.toml
COPY packages/connectors/files/pyproject.toml packages/connectors/files/pyproject.toml
COPY packages/connectors/factory/pyproject.toml packages/connectors/factory/pyproject.toml
COPY packages/connectors/sqlite/pyproject.toml packages/connectors/sqlite/pyproject.toml
COPY packages/connectors/s3/pyproject.toml packages/connectors/s3/pyproject.toml
COPY packages/integrations/openlineage/pyproject.toml packages/integrations/openlineage/pyproject.toml
COPY packages/integrations/dbt/pyproject.toml packages/integrations/dbt/pyproject.toml
COPY packages/integrations/airflow/pyproject.toml packages/integrations/airflow/pyproject.toml
COPY packages/integrations/dagster/pyproject.toml packages/integrations/dagster/pyproject.toml
COPY packages/integrations/prefect/pyproject.toml packages/integrations/prefect/pyproject.toml

COPY apps/api/datasentinel_api apps/api/datasentinel_api
COPY apps/worker/datasentinel_worker apps/worker/datasentinel_worker
COPY packages packages
COPY migrations migrations
COPY alembic.ini ./
COPY examples examples

RUN uv sync --frozen --all-packages --no-dev \
    && rm -rf /tmp/uv-cache /root/.cache /usr/local/lib/python3.13/site-packages/pip* /usr/local/bin/pip* \
    && chown -R app:app /app
USER app
EXPOSE 8000
CMD ["uvicorn", "datasentinel_api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
