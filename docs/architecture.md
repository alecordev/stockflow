# Architecture

```
browser --> frontend (Next.js, :3000) --/api/v1--> backend (FastAPI, :8000) --> SQLite + Parquet
                                                       |  run id, charts             ^
                                                       v                             |
                       Flower (:5555) <--events--    Redis   --run id--> worker (Celery), 1..n
```

| Part | Kind | Depends on |
|---|---|---|
| `packages/engine` | Library and command line | |
| `packages/jobs` | Library: storage, execution, queue | engine |
| `apps/backend` | Service | jobs, engine |
| `apps/worker` | Service, scales on its own | jobs |
| `apps/flower` | Service, optional | Redis |
| `apps/frontend` | Service | HTTP contract of the backend |

Without `STOCKFLOW_REDIS_URL` the backend executes runs itself, and Redis, worker and Flower are not
needed.

**The engine is a library, not a service.** It knows nothing of HTTP. The command line and the API
call the same functions, so a model gives the same numbers everywhere. It lives in `packages/`
because it is not deployed on its own.

**The frontend proxies the API.** Browsers talk to one origin, so there is no CORS and the API needs
no public port. The proxy reads `BACKEND_URL` at run time: one image serves every environment.

**Short simulations are answered at once.** `POST /models/live` simulates inside the API within narrow
limits, for sliders and games. It stores nothing. Everything else is a run.

**A run is a background job.** `POST /runs` checks the request, copies the model text into the run,
and queues its id. A worker simulates, writes progress to SQLite and saves Parquet files. The browser
follows with server-sent events. Editing a model never changes the results of earlier runs.

**A story refers to runs.** It shows finished runs with the model text stored in them, so later edits change
nothing. The database refuses to delete a run that a story shows. Dashboards, maps and rules belong to the model
file instead.

**Dates and rules end before the solvers.** `modules.flatten` turns dates into numbers and rules into variables.
Solvers, analyses and exports know neither. Results get their dates back when they are shown.

**Exported pages are the same model in JavaScript.** Tests compare them with the engine.

**SQLite is the truth, Redis is transport.** Losing Redis loses no model, run or result.

**One result format.** `stockflow.results.RunOutput` (tables and metadata) feeds storage, charts,
reports and the API. A new output format starts from it, never from solver internals.

## Decisions

Every design question, its answer and the open ones: [decisions.md](decisions.md).

## Growing beyond one machine

Workers scale on one machine today, because they share SQLite and a volume. To use several, move
`Store` to PostgreSQL and results to object storage. Both are in `packages/jobs`; the engine, the
queue and the HTTP contract stay the same.
