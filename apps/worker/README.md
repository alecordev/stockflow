# Stockflow worker

A Celery worker that executes runs. It takes the id of a run from Redis, reads the run from the shared
data folder, simulates, and saves the results there. Design: [docs/architecture.md](docs/architecture.md).

With Docker, as part of the stack in the root, or more of them next to a running stack:

```sh
docker compose up -d --scale worker=3
docker compose -f apps/worker/docker-compose.yml up --build -d
```

Without Docker, from the repository root, with a Redis on this machine:

```sh
export STOCKFLOW_REDIS_URL=redis://localhost:6379/0    # the same for the API
uv run stockflow-worker
```

| Variable | Default | Meaning |
|---|---|---|
| `STOCKFLOW_REDIS_URL` | required | Queue |
| `STOCKFLOW_DATA_DIR` | `data` (image: `/data`) | The same folder as the API |
| `STOCKFLOW_WORKERS` | cores - 1, at most 4 (compose: 2) | Simultaneous runs in this worker |
| `STOCKFLOW_THREADS` | cores, at most 8 (compose: 4) | Threads for one batch, such as a sensitivity run |
| `STOCKFLOW_RUN_TIMEOUT_SECONDS` | `600` | Limit for one run; the same value as the API |

On Windows a worker executes one run at a time, whatever `STOCKFLOW_WORKERS` says. Use it for
development only: Celery does not support Windows.

Tests: `uv run pytest apps/worker`.
