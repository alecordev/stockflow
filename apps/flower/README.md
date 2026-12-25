# Flower

The web monitor of the queue: workers, runs that wait, execute or failed, and their durations. The id
of a task is the id of its run. There is no code of ours here, only a locked set of packages.

```sh
docker compose up -d flower                                     # in the stack; http://localhost:5555
docker compose -f apps/flower/docker-compose.yml up --build     # alone, next to a running stack without its own Flower
CELERY_BROKER_URL=redis://localhost:6379/0 uv run celery flower # without Docker
```

| Variable | Default | Meaning |
|---|---|---|
| `CELERY_BROKER_URL` | `redis://redis:6379/0` | The Redis to watch |
| `FLOWER_BASIC_AUTH` | none | `user:password`. Without it Flower only shows; it refuses control |
| `FLOWER_PORT` | `5555` | Port on this machine (compose) |

Every [option of Flower](https://flower.readthedocs.io/en/latest/config.html) works as a `FLOWER_*`
variable. Prometheus metrics are at `/metrics`.

More: [docs/operation.md](docs/operation.md).
