# Runbook

## Run

| Goal | Command |
|---|---|
| Everything | `docker compose up --build -d`, then http://localhost:3000 |
| More simultaneous runs | `docker compose up -d --scale worker=3` |
| Extra workers beside a running stack | `docker compose -f apps/worker/docker-compose.yml up --build -d` |
| Flower beside a running stack, whose own was stopped | `docker compose stop flower`, then `docker compose -f apps/flower/docker-compose.yml up --build -d` |
| API alone, without a queue | `docker compose -f apps/backend/docker-compose.yml up --build` |
| Frontend alone | `docker compose -f apps/frontend/docker-compose.yml up --build` |
| Smaller API image, without PDF and Word reports | `WITH_DOCUMENTS=0 docker compose build backend` |
| Check a running stack from outside | `python scripts/smoke_test.py http://localhost:3000 --queue celery` |
| API without Docker | `uv run stockflow-api` from the repository root |
| Frontend without Docker | `npm ci && npm run dev` in `apps/frontend` |

PDF and Word reports need [Pandoc](https://pandoc.org) 3 and XeLaTeX (TeX Live or MiKTeX). The API image has them; without
Docker, install both and see `documents` in `GET /api/v1/ready`. On Debian or Ubuntu:
`apt install lmodern pandoc texlive-latex-recommended texlive-xetex`.

The stack has five services: `redis`, `backend`, `worker`, `flower` (http://localhost:5555) and
`frontend`. Redis and the API are not published.

| Check | Command |
|---|---|
| API process | `GET /api/v1/health` |
| API with its database and Redis | `GET /api/v1/ready`: 503 if one is missing |
| Workers | `docker compose exec worker sh -c 'celery -b $STOCKFLOW_REDIS_URL inspect ping'` |
| Everything | `docker compose ps` |

## Configure

Compose reads `.env` (see `.env.example`). From it, the root file passes on `STOCKFLOW_WORKERS`, `STOCKFLOW_THREADS`,
`STOCKFLOW_RUN_TIMEOUT_SECONDS`, `STOCKFLOW_MAX_QUEUED_RUNS`, `STOCKFLOW_MAX_UPLOAD_BYTES`, `STOCKFLOW_CACHE_SECONDS` and `STOCKFLOW_ALLOWED_HOSTS`.
The others are for running without Docker, or need a line in the Compose file. Variables of the API; the worker uses
those marked W, with the same values:

| Variable | Default | Meaning |
|---|---|---|
| `STOCKFLOW_REDIS_URL` W | none (root compose: set) | Queue and cache. Without it the API executes runs itself |
| `STOCKFLOW_DATA_DIR` W | `data` (image: `/data`) | Database and results |
| `STOCKFLOW_EXAMPLES_DIR` | `examples` | Bundled models, synchronised at startup |
| `STOCKFLOW_HOST`, `STOCKFLOW_PORT` | `127.0.0.1`, `8000` | Listening address |
| `STOCKFLOW_WORKERS` W | cores - 1, at most 4 (compose: 2) | Simultaneous runs, in each worker or in the API without a queue |
| `STOCKFLOW_MAX_QUEUED_RUNS` | `50` | Active runs before the API answers 429 |
| `STOCKFLOW_RUN_TIMEOUT_SECONDS` W | `600` | Limit for one run |
| `STOCKFLOW_MAX_UPLOAD_BYTES` | `10000000` | Limit for one uploaded file: Vensim models, CSV and Excel tables |
| `STOCKFLOW_THREADS` W | cores, at most 8 (compose: 4) | Threads for the simulations of one batch (sensitivity, calibration, policies) |
| `NUMBA_CACHE_DIR` W | user cache (images: `/cache/numba`) | Compiled time loops. Must be writable. In Docker a volume of its own, which may be deleted at any time |
| `STOCKFLOW_CACHE_SECONDS` | `86400` | How long drawn charts stay in Redis |
| `STOCKFLOW_ALLOWED_HOSTS` | `[]` | JSON list of the names with dots under which people reach the platform, such as `["models.example.org"]`. `localhost`, addresses and names without dots always work |
| `STOCKFLOW_CORS_ORIGINS` | `[]` | JSON list; only needed when a browser calls the API directly |

The frontend needs `BACKEND_URL`, read at run time. Only for the root compose file: `FRONTEND_PORT`,
`FLOWER_PORT`, `FLOWER_BASIC_AUTH` (`user:password`), `REDIS_MAXMEMORY` (`256mb`) and `WITH_DOCUMENTS` (`1`, when building).

## Checks

Nothing runs on GitHub. Run the suites under [Commands](AGENTS.md#commands) yourself, and on a machine with Docker the whole stack:

```sh
docker compose up --build --detach --wait --scale worker=2
python scripts/smoke_test.py http://localhost:3000 --queue celery --documents
docker compose stop
```

`uv run python scripts/check_exports.py python julia r matlab` runs the exported programs where these languages are installed.
`.github/disabled` keeps a workflow with all of this, and settings for Dependabot; GitHub ignores that folder.

**Treat Docker as untried:** the images were never built on the development machine.

## Security

There is **no authentication**. Compose publishes ports on `127.0.0.1` only, and Redis, which has no
password, not at all. Flower shows but does not control until `FLOWER_BASIC_AUTH` is set. Before exposing the
platform, put it behind a proxy that authenticates users and terminates TLS, and name its address in
`STOCKFLOW_ALLOWED_HOSTS`. Requests of other websites, sent by the browser of a user, are refused. Models cannot execute
code: equations pass a whitelist (see `packages/engine/docs/architecture.md`). They can use CPU
and memory; the limits above bound that. Exported pages contain the whole model: whoever has the file can read its
equations. Everybody who reaches the platform can change every model and story.

## Data

Everything that matters is in the data folder (volume `stockflow_data`): `stockflow.db` (SQLite) and
`runs/<id>/` (Parquet and JSON). Stories are in the database, so the backup below contains them; dashboards, maps
and rules are part of the models. Runs are kept until deleted in the interface or with
`DELETE /api/v1/runs/{id}`. A run that a story shows cannot be deleted (409), nor its model.

The volume `stockflow_redis` holds waiting messages and the cache. It needs no backup: the API sends
waiting runs again when it starts, and within a minute when the queue was emptied.

Back up with the API and the workers stopped, so that database and results agree:

```sh
docker compose stop backend worker
docker run --rm -v stockflow_data:/data -v "$PWD":/backup alpine tar czf /backup/stockflow.tgz -C /data .
docker compose start backend worker
```

Restore by extracting the archive into an empty volume while both are stopped.

## Operate

With the queue (root compose):

- **Scale** with `--scale worker=N` or `STOCKFLOW_WORKERS`. All workers must be on the machine with the
  data volume; SQLite does not work over a network file system.
- **Restarting the API** affects no run. **Stopping a worker** gives its runs 60 s to finish; after
  that they fail as "the worker stopped responding" and must be started again.
- **Emptying Redis** loses no data. The API sends waiting runs again within a minute.

Without it (API alone):

- **One API process per data folder.** At startup the API marks unfinished runs as interrupted, so a
  second process, or `uvicorn --workers 2`, would fail the runs of the first.
- **Restarting** cancels active runs.
- **Never point both kinds at the same data folder:** the one without a queue would fail the runs of
  the other when it starts.

Both:

- **Stopping leaves no process behind,** with or without Docker. `Ctrl+C`, `docker compose stop` and SIGTERM end requests
  within 5 s and the API's own runs within 10 s more. If the API or a worker is killed, its processes notice and end
  themselves within seconds.
- **Upgrade:** back up, pull, `docker compose up --build -d`. Columns that are
  new are added at startup. A release with any other change of the tables must say how to convert.

## Troubleshoot

| Symptom | Cause and action |
|---|---|
| "cannot compute 'x' at time t: division by zero" | Use `zidz` or `xidz`, or correct the equation |
| "'x' is no longer a finite number" | The step is too large for the fastest delay: use a quarter of it or less, or `rk4` |
| "simultaneous equations: a -> b -> a" | An algebraic loop: put a stock or a delay in it. "At the initial time": give one stock a numeric initial value |
| "rk45 needs more than 10,000 inner steps" | The model is stiff: use the method `stiff`. Or it diverges: check its equations |
| The first minute after an installation or upgrade is slower | The time loops are being compiled, 30 to 40 s; runs work meanwhile, but slower. Later starts read them from the volume `/cache` |
| "the run would save N values" | Set a larger `save_step` |
| "the worker process stopped" | Usually out of memory: fewer sensitivity runs or outputs, or more memory |
| "the worker stopped responding" | The worker was killed: see `docker compose logs worker`, often out of memory |
| Runs stay "queued" | No worker is connected: `docker compose ps worker`, Flower, and the same `STOCKFLOW_REDIS_URL` on both sides. |
| No PDF or Word under *Download*, or 501 | Pandoc or XeLaTeX is missing: see *Run*. A 500 names the problem in the log of the API |
| "without a response" | A run ignored its time limit; its process was ended. Use a larger step or fewer runs |
| 413 when uploading | The file is larger than `STOCKFLOW_MAX_UPLOAD_BYTES` |
| 403 "is not a name of this server" | The platform is reached under a new name: add it to `STOCKFLOW_ALLOWED_HOSTS` |
| 409 when deleting a run or model | A story shows it: change or delete the story first |
| "dates need time.origin" | The model uses dates: give it the date at time 0 |
| Forecast check without a verdict | Fewer than ten hidden points, or the calibration did not settle: more data, earlier cutoffs, more `samples` |
| Tipping points: incomplete | The search stops after ten seconds: choose a narrower range |
| 422 for equilibria or tipping points | The equations depend on time or chance; such a model has no steady states |
| Cancelling takes long after the first start | The worker is still compiling its time loops, up to 40 s, and stops afterwards |
| 413 from `/models/live` | The model is too large to follow sliders or to play: start a normal run |
| 503 when starting runs | Redis is not reachable: `GET /api/v1/ready`, `docker compose logs redis` |
| "the server is busy" (503) | Too many slow computations at once: try again in a moment |
| "This version of Stockflow cannot read the model" | A newer version is stricter: correct the text shown there and save it |
| 429 when starting runs | The queue is full: wait, cancel runs, or raise the limit |
| Progress does not move behind a proxy | The proxy buffers `/events`: turn buffering off for that path |
| Frontend answers 502 | `BACKEND_URL` is wrong or the API is down |

Logs: `docker compose logs -f backend worker`. Unexpected failures of a run appear in the log of the
process that executed it, with its id.
