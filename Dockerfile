FROM python:3.12-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY app/ ./app/
COPY mcp_servers/ ./mcp_servers/
COPY ui/ ./ui/
COPY scripts/ ./scripts/

RUN mkdir -p data/kb data/uploads data/exports .cache/fastembed