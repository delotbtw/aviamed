FROM python:3.13-slim

# WeasyPrint runtime libs + fonts with Cyrillic support
RUN apt-get update && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /srv
# XDG_CACHE_HOME: writable cache for fontconfig (app runs as non-root without home)
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PATH="/srv/.venv/bin:$PATH" XDG_CACHE_HOME=/tmp/.cache

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app

# The build leaves a root-owned cache directory; fontconfig must be able to write its own while rendering PDFs.
RUN useradd --system --no-create-home app && rm -rf /tmp/.cache
USER app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2", "--proxy-headers"]
