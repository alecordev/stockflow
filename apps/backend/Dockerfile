# syntax=docker/dockerfile:1
# Build context: the repository root (the API depends on packages/).
#   docker build -f apps/backend/Dockerfile -t stockflow-backend .
# Without PDF and Word reports the image is much smaller: add --build-arg WITH_DOCUMENTS=0

FROM ghcr.io/astral-sh/uv:0.11-python3.13-trixie-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_NO_DEV=1
WORKDIR /app

# Third-party packages change rarely: this layer is reused until uv.lock changes.
COPY pyproject.toml uv.lock ./
COPY packages/engine/pyproject.toml packages/engine/
COPY packages/jobs/pyproject.toml packages/jobs/
COPY apps/backend/pyproject.toml apps/backend/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-workspace --package stockflow-api

COPY packages packages
COPY apps/backend apps/backend
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-editable --package stockflow-api

FROM python:3.13-slim-trixie
# Pandoc writes the reports, XeLaTeX sets the PDF. Large and stable, so this layer comes first.
ARG WITH_DOCUMENTS=1
RUN if [ "$WITH_DOCUMENTS" = 1 ]; then \
        apt-get update \
        && apt-get install --yes --no-install-recommends \
            lmodern pandoc texlive-latex-recommended texlive-xetex \
        && rm -rf /var/lib/apt/lists/* /var/log/apt /var/log/dpkg.log; \
    fi
RUN useradd --system --uid 10001 --create-home stockflow \
    && install -d -o stockflow -g stockflow /data /cache
COPY --from=build /app/.venv /app/.venv
COPY LICENSE NOTICE THIRD_PARTY_NOTICES.md /app/
COPY examples /app/examples
# OpenBLAS would start a thread for each core in every process; runs have threads of their own.
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib \
    NUMBA_CACHE_DIR=/cache/numba \
    OPENBLAS_NUM_THREADS=1 \
    TEXMFVAR=/tmp/texmf \
    XDG_CACHE_HOME=/tmp/cache \
    STOCKFLOW_HOST=0.0.0.0 \
    STOCKFLOW_DATA_DIR=/data \
    STOCKFLOW_EXAMPLES_DIR=/app/examples
USER stockflow
WORKDIR /app
# /cache keeps compiled time loops, so that only the first container of an image compiles them.
VOLUME ["/data", "/cache"]
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2)"]
CMD ["stockflow-api"]
