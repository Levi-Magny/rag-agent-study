FROM ghcr.io/astral-sh/uv:0.12.12 AS uv
FROM python:3.14-slim

COPY --from=uv /uv /uvx /bin/
WORKDIR /app
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src/ src/
COPY alembic/ alembic/
COPY alembic.ini ./
COPY docker/start-api.sh /app/start-api.sh
RUN uv sync --locked --no-dev
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglib2.0-0 libgomp1
RUN python -c "import my_agent.api"

EXPOSE 8000
CMD ["sh", "/app/start-api.sh"]
