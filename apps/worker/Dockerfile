# syntax=docker/dockerfile:1
# Build context: the repository root (the worker depends on packages/).
#   docker build -f apps/worker/Dockerfile -t stockflow-worker .

FROM ghcr.io/astral-sh/uv:0.11-python3.13-trixie-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_NO_DEV=1
WORKDIR /app

# Third-party packages change rarely: this layer is reused until uv.lock changes.
COPY pyproject.toml uv.lock ./
COPY packages/engine/pyproject.toml packages/engine/
COPY packages/jobs/pyproject.toml packages/jobs/
COPY apps/worker/pyproject.toml apps/worker/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-workspace --package stockflow-worker

COPY packages packages
COPY apps/worker apps/worker
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-editable --package stockflow-worker

FROM python:3.13-slim-trixie
# The same user as in the API image, because both write to the data volume.
RUN useradd --system --uid 10001 --create-home stockflow \
    && install -d -o stockflow -g stockflow /data /cache
COPY --from=build /app/.venv /app/.venv
COPY LICENSE NOTICE THIRD_PARTY_NOTICES.md /app/
# OpenBLAS would start a thread for each core in every process; runs have threads of their own.
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib \
    NUMBA_CACHE_DIR=/cache/numba \
    OPENBLAS_NUM_THREADS=1 \
    STOCKFLOW_DATA_DIR=/data
USER stockflow
WORKDIR /tmp
# /cache keeps compiled time loops, so that only the first container of an image compiles them.
VOLUME ["/data", "/cache"]
# The worker answers through Redis, also while it is busy with a run.
HEALTHCHECK --interval=30s --timeout=15s --start-period=60s --retries=3 \
    CMD celery -b "$STOCKFLOW_REDIS_URL" inspect ping -t 5 -d "celery@$HOSTNAME" || exit 1
CMD ["stockflow-worker"]
