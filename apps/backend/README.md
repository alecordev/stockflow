# Stockflow API

FastAPI service for models, background runs, results and reports. Alone it executes runs in its own
processes; with `STOCKFLOW_REDIS_URL` it sends them to [workers](../worker). Contract:
[docs/api.md](docs/api.md). Design: [docs/architecture.md](docs/architecture.md). Settings and
operation: [RUNBOOK.md](../../RUNBOOK.md).

From the repository root:

```sh
uv run stockflow-api                       # http://localhost:8000/docs
uv run pytest apps/backend/tests/unit                                       # nothing external
uv run pytest apps/backend/tests/functional -n 3 --dist loadgroup           # real processes, HTTP only
STOCKFLOW_TEST_URL=http://localhost:8000 uv run pytest apps/backend/tests/functional   # a deployment
docker compose -f apps/backend/docker-compose.yml up --build
```

```sh
curl -X POST localhost:8000/api/v1/runs -H "content-type: application/json" \
  -d '{"model_id": "example-epidemic", "kind": "simulate", "scenarios": ["base", "vaccination"]}'
```
