# Engineering guide

For people and coding agents who change the code. How to report, propose and submit: [CONTRIBUTING.md](CONTRIBUTING.md).

Stockflow is a system-dynamics platform: a Python engine, a FastAPI service, Celery workers and a
Next.js interface. Read [docs/architecture.md](docs/architecture.md) and
[docs/decisions.md](docs/decisions.md) before structural changes.

## Requirements of the project

Keep these true; changing one is a decision to discuss first.

- Models are configuration files: YAML, TOML and JSON, all equivalent.
- The engine computes, stores the data points, and draws charts with Matplotlib, Seaborn and Plotly.
- It covers the general functionality of Vensim. Compatibility is not a goal: a converter turns
  `.mdl` files into our format, and the format is free to be better.
- Python is managed with **uv**. Services live in `apps/`, each with its own Dockerfile,
  `docker-compose.yml`, `docs/` and ignore files. Images are small, cached and non-root.
- Backend: FastAPI. Frontend: current Next.js and Tailwind, modern, light and dark, with animation
  where it explains the simulation. Runs execute in the background.
- Long work runs in Celery workers through Redis. The worker and Flower are services of their own, and
  workers scale independently. The root `docker-compose.yml` runs the entire stack.
- Unit tests cover all interfaces and mock external services. Functional tests exercise the API
  directly; tests of the interface in a browser are separate and do not exist yet.
- Everything is documented. Decisions and answers are recorded and kept current.
- Features and speed come before more compatibility with Vensim. No AI assistant.
- `CLAUDE.md` only points to this file.

## Commands

From the repository root unless noted:

```sh
uv sync                                     # install Python packages
uv run pytest packages/engine -n auto       # engine
uv run pytest packages/jobs apps/worker apps/backend/tests/unit tests       # services and interfaces
uv run pytest apps/backend/tests/functional -n 3 --dist loadgroup           # API over HTTP, real processes
uv run ruff check . && uv run ruff format --check .
uv run mypy packages/engine/src packages/jobs/src apps/backend/src apps/worker/src
uv run stockflow-api                        # API on :8000; executes runs itself without STOCKFLOW_REDIS_URL
uv run python scripts/check_exports.py python      # exported programs give the engine's numbers
python scripts/smoke_test.py http://localhost:3000  # a running platform, from outside
uv run stockflow-worker                     # a worker; needs STOCKFLOW_REDIS_URL
UPDATE_SIGNATURES=1 uv run pytest tests     # after an intended change of a public interface
cd apps/frontend && npm run lint && npm run typecheck && npm test && npm run build
```

All must pass before work is called done. The suites are independent: run them in parallel.

## Where things go

| Change | Place |
|---|---|
| Equation function | Follow "Add a function" in `packages/engine/docs/architecture.md` |
| How to use a feature | A guide in `docs/guide/`, linked from `docs/README.md`; `README.md` and `RUNBOOK.md` if they mention it |
| Model format | `schema.py`, `docs/model-format.md`, one example, frontend types |
| Endpoint or field | `apps/backend/docs/api.md` first, then `routes/` and `schemas.py` in the backend, and `apps/frontend/src/lib/api.ts` |
| Speed | `scripts/benchmark.py` before and after; update the table in `docs/decisions.md` |
| Chart | Decide content in `build_figures`; renderers only draw |
| SQL | `packages/jobs/src/stockflow_jobs/store.py` only. New column: add it in `prepare` too |
| New kind of run | `_SPECS` and `_compute` in `execution.py`, `RunKind` in `schemas.py`, `KIND` in the frontend, `apps/backend/docs/api.md` |
| What a run does | `packages/jobs/.../execution.py`, used by both ways of running |
| Python dependency or workspace member | `uv lock`; a new member is copied in the Dockerfiles of the services that use it |
| Design question answered or changed | `docs/decisions.md`, in the same change |

## Rules

1. **Correct numbers first.** Test numerical code against a closed form, a conservation law or a hand
   calculation, not against its own output. After changing the solver or the converter, run
   `scripts/crosscheck_pysd.py` on a folder of Vensim models.
2. **Investigate every difference.** Name the cause before calling it noise or somebody else's bug.
3. **Never execute model text.** Extend the whitelist in `expressions.py`, with tests for what stays
   rejected.
4. **Python, NumPy and machine code must agree.** Every function exists in `SCALAR`, `VECTOR` and
   `native.py`, and appears in `CASES` of `test_native.py`.
5. **Errors speak to modellers:** variable, time, and what to do. Report all problems at once.
6. **Contract before code** for anything between backend and frontend.
7. **Charts:** one unit per axis, fixed colour order, colour follows the variable, at most eight
   series, and dark mode has its own colours.
8. Do not commit third-party `.mdl` files; many are copyrighted. That goes for their numbers and tables too: use your
   own, and name the source of a structure in `examples/README.md`. Mark invented data as synthetic.
9. **Record decisions.** A new or changed decision goes to `docs/decisions.md` with
   its reason. Replaced decisions stay, marked as replaced.
10. **SQLite is the truth, Redis is transport.** Nothing may be lost when Redis is emptied, and every
    message must be harmless when it arrives twice.
11. **Unit tests mock with `create_autospec`,** never a bare `Mock`, so that wrong calls fail. What mocks
    cannot show (restarts, lost workers, a missing Redis) belongs in the functional tests.
12. **Measure before caching.** Cache what is slow, small and immutable. Every key expires.
13. Comments explain why. Documentation states facts that were checked, and says what was not.

## Lessons learned

- **Runge-Kutta and pulses.** Evaluated at stage times, a one-step pulse delivers a third of its area.
  Discontinuous inputs must be constant within a step (`th` in generated code).
- **Time is `start + n * step`**, never a running sum, and comparisons use the middle of the step.
- **Python raises where NumPy returns `inf`.** Division, `log` and `pow` differ between single runs
  and batches. Single runs raise and name the variable; batches count failed runs.
- **Measure the compiler, not only the code.** Numba needs a second for each model; writing LLVM code took
  10 ms. LLVM slows down with the length of a function, so equations are split into functions.
- **Errors at trial values are not errors.** Newton's method may leave the domain of a logarithm. Shorten
  the step; report only what happens at accepted values.
- **An early exit must say why.** The adaptive methods once returned unfinished steps when the inner step
  became tiny. "Too small to continue" and "finished" are different results.
- **Numba refuses a cache folder that it cannot write to.** The images set `NUMBA_CACHE_DIR` to a
  volume. Each image has its own: Numba compares the date of the source file, so two images would replace each other's cache.
- **Reference counting dominates small compiled functions.** `_small` in `kernels.py` turns it off with `_nrt=False`,
  a private option of Numba: check it when upgrading.
- **Celery stops a process that needs more than four seconds to start.** Warm up in a thread.
- **A faster engine breaks tests that need slow runs.** It happened twice to `SLOW` in the functional tests.
- **A time limit makes tests depend on the load.** The search for tipping points stops after ten seconds and then finds
  fewer points. Tests of numbers get a long limit; one test checks the limit.
- **A mock that is kinder than the API hides bugs.** Results list no constants; the mock did, so the story editor
  offered none with the real API. Change the mock with the contract, and look at every page with the real API.
- **Compiling cannot be interrupted.** A new worker with an empty cache accepts runs but cannot cancel them until
  its time loops are compiled. Tests must allow for that.
- **Samples in documents break unseen.** The main one in `model-format.md` was invalid. `tests/test_documents.py` runs them.
- **YAML flow mappings end at a comma.** `{equation: max(a, b)}` is broken; quote the equation.
- **Parameters that are accepted must be used.** `with_decisions` took overrides and dropped some; test
  each input for its effect.
- **An agent changes state once per step,** so mean stays are half a step too long.
- **Boolean NumPy arrays cannot be subtracted.** Comparisons in vector code are multiplied by 1.0.
- **PyYAML's C loader ignores an overridden `compose_node`.** Aliases are rejected by scanning events.
- **YAML 1.1** reads `1e-3` as text, and `on`, `off`, `yes`, `no` as booleans.
- **A pair of `$` starts mathematics in Matplotlib.** Units such as `$/unit` are escaped.
- **`dict(frame.groupby(...))` fails**, because `keys` is an attribute there; use `dict(iter(...))`.
  Read the changes made by `ruff --unsafe-fixes` and rerun the tests.
- **Cold workers are slow.** On one cold start the first run waited 13 seconds for imports, so
  workers start with the server, and `execution.py` must not import FastAPI or the chart modules.
- **Compression buffers server-sent events.** Keep `/events` out of it, here and in proxies.
- **Next.js `rewrites` are fixed at build time.** The API proxy is a route handler so that
  `BACKEND_URL` works at run time.
- **A worker can die without a word.** Only a heartbeat reveals it; without one, a run stays "running"
  forever. It comes from a thread, because compiling and saving report no progress.
- **A service on localhost is reachable from the web.** Any page in the browser can send it requests, or point its own name
  at 127.0.0.1. `origin.py` refuses both; a new way into the API must pass it.
- **Check the size before building it.** Count with a product, not with the list; give loops over user input a budget;
  never put two unbounded repetitions that match the same characters side by side in a pattern. The limits of a request
  must hold while it arrives. New ways to blow up go into `test_hostile.py`.
- **A process pool outlives a killed parent.** Its workers waited forever, each with its memory; dozens of them made
  tests fail. `warm_up` in `execution.py` now watches the parent. Every new pool needs it as its initializer.
- **Callbacks of a process pool run under its lock.** Submitting again from `add_done_callback` blocked the API for good when a
  process died while runs waited. Hand the work to another thread, and test it with real processes: a mocked pool has no lock.
- **`max_tasks_per_child` of `ProcessPoolExecutor` hangs** (Python 3.13, 8 of 8 trials). `LocalRunner.maintain` replaces the
  whole pool while nothing runs.
- **Ctrl+Break reaches a whole process group on Windows.** Pool processes ignore it like Ctrl+C, or they die before the API
  can record their runs as cancelled.
- **Three versions of a solver drift apart.** Python, machine code and JavaScript must reject a failed trial step in the same
  way; the test of the JavaScript export found the one that was forgotten.
- **Waiting threads are used threads.** 40 requests that waited for a lock stopped the whole API, also its health check.
  Use `limits.Turns`, which refuses instead.
- **SQLite's timeout does not cover `PRAGMA journal_mode`.** Two programs that started together on a new folder failed
  with "database is locked" in a third of the trials; `prepare` repeats it.
- **A row can be gone at the second look.** Between reading and writing somebody may delete it. Test this by letting a
  mock change its answer.
- **Celery reserves messages.** By default a busy worker holds back runs that others could start: hence
  late acknowledgement with a prefetch of one.
- **Celery's retries hide a missing Redis.** Publishing does not retry, so the API answers in seconds.
- **Celery on Windows** works only with `--pool=solo`.
- **uv installs one package of a workspace** (`--frozen --package x`) with only the `pyproject.toml` files
  of `x` and of the members it depends on. Copy just those into an image, or its cache breaks often.
- **Snapshots of signatures** must drop memory addresses and the names of platform classes.
- **Vensim files** come in UTF-8 and Windows-1252, with continued lines, comments in braces and
  repeated lookup points. Rewrite them as bytes, or accents and line ends break.

## Way of working

- Fix the interface between parts first, then build the parts in parallel.
- Verify in the real thing: run the CLI, call the API, look at the page in both themes.
- Say what was not verified, and correct *Status* in the README when that changes. As of 2026-12-24: no image was built,
  Compose never ran, queue tests used an imitation of Redis on Windows, not a real Redis or Celery's process pool on
  Linux, and exports to Julia, R and MATLAB were never executed. PDF and Word reports were checked with Pandoc 3.9 and MiKTeX on
  Windows, not with the versions in the image.
