# One image for the API (which also serves the web app), the worker, migrations and the CLI.
FROM node:22-slim AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web ./
RUN npm run build

FROM python:3.12-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.12-slim
WORKDIR /app
RUN useradd --system --no-create-home tracer
COPY --from=app /app/.venv ./.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY --from=web /web/dist ./apps/web/dist
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 ENVIRONMENT=production HTTP_HOST=0.0.0.0
USER tracer
EXPOSE 8000
CMD ["tracer", "serve"]
