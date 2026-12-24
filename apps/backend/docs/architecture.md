# API design

| Module | Job |
|---|---|
| `main` | Middleware, error format, services and lifecycle of the application |
| `routes/` | One module for each part of the API: `service`, `models`, `stories`, `runs`, `results` |
| `dependencies`, `responses` | What routes receive; files and sandboxed pages that they return |
| `schemas`, `settings` | Bodies; `STOCKFLOW_*` variables |
| `models` | Cache of parsed models, their graphs and equations; summaries, copies, bundled examples |
| `jobs` | Where runs execute: `LocalRunner` (process pool) or `CeleryRunner` (workers) |
| `limits` | Refuses requests that are too large while they arrive; how many slow computations run at once |
| `origin` | Refuses foreign host names and changes from other websites, for every request |
| `cache` | Rendered charts in Redis, or no cache |
| `stories` | Checks that each block of a story fits its run; prepares stories for download |

Storage and the execution of runs are in [`packages/jobs`](../../../packages/jobs/README.md).

`STOCKFLOW_REDIS_URL` chooses `CeleryRunner` and `RedisCache` together, or neither. Routes receive the
store, the runner and the cache as dependencies; the unit tests replace them there.

## Life of a run

`queued`, then `running`, then `succeeded`, `failed` or `cancelled`. `finish_run` changes only active
runs, so the first final status wins when a cancellation and a completion coincide.

- The request is checked against the model before it is queued: bad input is a 422, not a failed run.
- The run stores the model text. Later edits do not affect it.
- It is stored before it is queued. If the queue cannot be reached it is deleted again (503).
- `/events` sends the run whenever it changes. Event streams bypass compression.

| | Local | Celery |
|---|---|---|
| API is killed | Its processes end too; active runs fail at the next start | Workers go on |
| API restarts | Active runs fail as interrupted | Runs continue; waiting ones are sent again |
| Redis is emptied | Does not apply | Runs that wait for 30 s while the queue is empty are sent again |
| Worker dies | Noticed at once | Noticed after 60 s without heartbeat |
| API processes per data folder | One | Several are possible |

## Work inside the API

Live simulations, equations, equilibria, exports, loop scores and causes are computed in the API process,
in its threads. Machine code runs without Python's lock, so other requests go on. Loop scores and causes
repeat the simulation of the run from its stored text, because results do not contain hidden variables.
Limits: 3 seconds and 2,000,000 values for a live simulation, four at the same time.

Slow computations, live simulations and drawings take turns (`limits.Turns`). A few requests may wait; more get 503 at
once, because requests share 40 threads and waiting ones would block all others. `/health` needs no thread.

## Choices

- Routes are plain functions and run in threads, because SQLite, pandas and Matplotlib block.
  Matplotlib is not thread-safe and is used under a lock.
- Results are immutable, so recent ones stay in memory, up to 256 MB together, and drawn charts stay in Redis.
- A stored text that a newer version refuses is returned with its `problems`, so that its owner can repair it.
- Rows can disappear while a request works on them. Routes pass each row through `found`, which answers 404.
- Charts and reports contain text from models. They are served with a sandbox policy, which gives
  them an opaque origin without access to the API.
- Long series are reduced for display by keeping the most unusual row of each interval, so short
  pulses stay visible. Exports always contain every saved value.
