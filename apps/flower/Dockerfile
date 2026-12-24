# syntax=docker/dockerfile:1
# Build context: the repository root, for the lock file.
#   docker build -f apps/flower/Dockerfile -t stockflow-flower .

FROM ghcr.io/astral-sh/uv:0.11-python3.13-trixie-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_NO_DEV=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY apps/flower/pyproject.toml apps/flower/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-workspace --package stockflow-flower

FROM python:3.13-slim-trixie
RUN useradd --system --uid 10001 --create-home flower
COPY --from=build /app/.venv /app/.venv
COPY LICENSE NOTICE THIRD_PARTY_NOTICES.md /app/
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER flower
WORKDIR /tmp
EXPOSE 5555
HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:5555/healthcheck', timeout=2)"]
# Reads CELERY_BROKER_URL and FLOWER_* variables.
CMD ["celery", "flower", "--port=5555"]
