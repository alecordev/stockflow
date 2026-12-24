# Decisions

The design, its reasons, and what is open. **Keep this file current:** when a decision
is made or changes, add or edit its entry in the same change as the code. A replaced
decision stays, marked "Replaced by", so that its reasons are not lost.

Status: **Accepted** (built), **Open** (needs an answer), **Replaced**.

## Direction

**More compatibility with Vensim is no longer a priority; complete, current simulation features and
performance are.** Accepted. The converter stays as it is.

Measured on the development machine **before** the work that followed:

- A run of the epidemic example (800 steps, `rk4`) takes 5.3 ms. A hand-written Numba version of its
  equations takes 0.025 ms and gives the same peak, after 0.85 s of compilation. It omits lookups, data
  and the saving of auxiliaries, so the gain of a real implementation will be smaller.
- 10,000 sensitivity runs take 0.8 s, but 375 evaluations of a calibration take 2.4 s, because they
  execute one after another.
- **A defect, fixed since:** `sum` over an array of 400 elements failed with "nested too deeply", far below the
  documented limit of 20,000 variables. With 100 elements it worked.

### Wider simulation features and speed (D8 to D18)

| # | Decision | Reason |
|---|---|---|
| D8 | Compile equations with LLVM directly and the time loop with Numba, and keep the Python version | Numba alone needs about a second for each model, LLVM about 10 to 30 ms for a small one. The loop is the same for all models and compiled once per machine. Python remains for short runs and for errors that name the variable. *Agents and processes are compiled since D28* |
| D9 | A fifth method, `stiff` | Explicit methods need tiny steps when fast and slow processes mix |
| D10 | Modules are expanded before compiling: `upper.water` becomes `upper_water` | One compiler, one naming scheme in results |
| D11 | Agents and processes run beside the stocks and exchange values once per step | Each part keeps its natural method; the exchange is explicit and easy to explain |
| D12 | SymPy for LaTeX, equilibria, import and export; never in the time loop | It is exact but slow |
| D13 | Bayesian calibration samples the posterior with the model itself, without a neural network | No training, and it works for any model of this size |
| D14 | No AI assistant | Out of scope |
| D15 | Each change of a model's text is kept as a version, the latest 200 | Comparing and going back needs the text, not a list of edits |
| D16 | The visual editor changes the text in place (`stockflow.patch`), so comments survive | The file stays the model; the diagram is one way to edit it |
| D17 | Live simulation runs inside the API, limited to 3 seconds and 4 at a time | A queue adds more delay than such a run takes. Larger ones become normal runs |
| D18 | In a game, a changed constant becomes a sum of steps | The whole run is repeated with all decisions so far, so nothing has to be kept between requests. The same decisions can be saved as a run |

Measured **after** it, with `scripts/benchmark.py` (32 threads, best of several):

| Task | Before | After |
|---|---|---|
| Epidemic, one run | 5.3 ms | 0.8 ms compiled; 5.6 ms in Python |
| 1,000 runs | 175 ms | 12 ms |
| 10,000 runs | 787 ms | 85 ms |
| Calibration by optimisation | 2,391 ms | 69 ms |
| Bayesian calibration, 4,000 draws | not available | 1.0 s |
| 400 regions, 1,000 steps | failed | 27 ms, after 1.3 s of compiling |
| Agents in a network, one run | 73 ms | 8 ms |
| Agents in a network, 1,000 runs | about 74 s | 1.1 s |
| Clinic with queues, 1,000 runs | about 61 s | 0.5 s |
| Reaction and diffusion, 1,600 stocks, `stiff` | 14.4 s | 0.25 s, after 2.5 s of compiling |

"About" means extrapolated from 100 runs. The price of the last four rows: with an empty cache, the first start of a
process compiles for 30 to 36 s instead of about 10 s.

### Real data, sharing and deeper analysis (D19 to D28)

| # | Decision | Reason |
|---|---|---|
| D19 | A model may name the date at time 0 (`time.origin`). Dates become numbers when the model is expanded | Solvers, batches and exports know only numbers; dates are for people. Months and years follow the calendar |
| D20 | Rules become ordinary variables with the function `latch` | Sensitivity, calibration, exports and machine code handle rules without knowing them |
| D21 | A rule acts from the next step | It can then depend on anything without an algebraic loop |
| D22 | Forecast checks repeat a calibration of the model on early data and score the rest | The score answers the question that a good fit does not: does it predict? |
| D23 | Stories are kept in SQLite; dashboards, maps and rules in the model document | A story refers to runs, which exist only in one installation. The others belong to the model and travel with it |
| D24 | A run or model shown in a story cannot be deleted (409) | A story must not lose its figures silently. The database enforces it |
| D25 | A story uses the model text stored with its run | Later changes of the model do not change a published story |
| D26 | Standalone pages contain the model as JavaScript and call no server | They can be sent by mail and still work years later |
| D27 | *Replaced by D36.* Checks run in GitHub Actions: suites, images, the whole stack, and exports in their own languages | The development machine has no Docker, Julia, R or Octave |
| D28 | Agents and processes are compiled into the time loop; `stiff` uses a sparse Jacobian | Studies on such models took minutes. The random numbers stay the same as in Python, and tests compare both |

## Open source

### D29. Apache License 2.0

Accepted, 2026-12-24. The engine is a library that people should be able to use in notebooks, research and products, and
exported pages contain code of Stockflow that they must be able to pass on. Apache-2.0 allows both and grants patents.

- *Rejected:* AGPL-3.0. It would keep hosted changes open, but many organisations avoid it, and exported pages would have
  needed an exception.
- Contributions come under the same licence, without a separate agreement.
- Every package and image carries `LICENSE`, `NOTICE` and `THIRD_PARTY_NOTICES.md`. Python packages accept only licence
  files in their own folder, so these are copies: edit those in the root and copy them. A test compares them.

### D30. Examples have their own numbers or name their source

Accepted, 2026-12-24. The structure of a well-known model may be described anew, with its source named. Numbers, tables
and texts of textbooks may be protected and are not copied.

### D31. Without logins, the API still refuses strangers and floods

Decided on 2026-12-24, after a review before the first release.

- **Names and origins.** A page in the browser can send requests to a service on the same computer, or point its own name at
  it. The API answers only to addresses, names without dots and `STOCKFLOW_ALLOWED_HOSTS`, and refuses changes that other
  websites ask for. The check is in the API, not in the frontend, so that it also holds without the frontend.
- **Budgets.** Model text can be small and expand to anything. Limits are counted before the work, and requests while they
  arrive. The cost: a chain of comparisons cannot stand in the middle of another, and an equation nests at most 180 levels.
  Longer sums passed validation before, but could not run.

### D32. Reports as PDF and Word through Pandoc and LaTeX

Decided on 2026-12-24.

- The HTML report is the source. Pandoc turns a version with fixed pictures into Word, and into LaTeX that XeLaTeX sets as
  PDF. Equations stay mathematics in both.
- **They are optional programs, not Python packages.** Without them the platform offers the other formats, and `/ready`
  lists what is available. The API image contains them unless it is built with `WITH_DOCUMENTS=0`; the worker writes no
  reports, so its image does not.
- **They read text from models.** Pandoc runs with `--sandbox`, XeLaTeX without shell access and only with files in its own
  temporary folder. Both have a time limit.
- *Rejected:* printing the HTML page with a browser in the image, which is larger and gives no Word file; ReportLab or
  python-docx, which would mean a second and third layout to maintain.

### D33. No process outlives the application

Decided on 2026-12-24.

- **Asked to stop,** the API closes connections, ends report programs, cancels its own runs and gives its processes 10
  seconds before it kills them. Celery finishes the current runs first; Compose allows 60 seconds.
- **Killed,** it can do nothing, so every pool process watches its parent and ends itself.
- **A run that ignores its time limit,** for example inside compiled code, is recorded as failed and its process ends.
- When one process dies, the pool breaks for all. The run that was executing fails; the waiting ones get one more chance.
- **Requests that still wait for their turn** at a shutdown are refused, and no report program starts any more.
- **Processes are replaced** after about 50 runs each, which returns memory: by Celery, or by the API while nothing runs.

### D34. Conditions on `time` are not constant within a step

Decided on 2026-12-24. `step()` and `pulse()` switch exactly with every method. `if time >= 3` and data with `mode: hold` are
evaluated at the stages of Runge-Kutta methods, an error of up to half a step. Moving them to the start of the step would
change what an equation in `time` means and all exports; the format documents it and names the exact functions instead.

### D35. Overload is refused, and what is lost is repaired

Decided on 2026-12-24.

- Slow requests take turns, few may wait, and the rest get 503 at once. *Why:* all requests share 40 threads.
- The API sends waiting runs again when the queue is empty, not only at its start.
- A stored model that a newer version refuses stays readable as text, with its problems, so that its owner can repair it.
- Bundled examples that a new version no longer has disappear. One with runs becomes a model of the user, because the runs are
  theirs.
- Results stay in memory by size, not by number, and huge ones are not exported as JSON.

### D36. No automation on GitHub

Decided on 2026-12-24. The repository is a plain one: no workflow and no Dependabot. Both files stay in `.github/disabled`,
which GitHub ignores. The cost: whoever changes something runs the checks, and nobody is told about new versions.

## Services

### D1. SQLite and Parquet files hold the data

Accepted. SQLite stores models and the state of runs; results are Parquet files beside it. It is the
only source of truth: Redis can be emptied without losing a model or a result.

- *Why:* nothing to operate, and the load is a few small writes per second.
- *Limit:* its WAL mode needs shared memory, so the API and all workers must be on **one machine**
  and share a local volume, not a network file system.
- *When to change:* workers on several machines. Then `Store` moves to PostgreSQL and results to
  object storage. All SQL is in `packages/jobs/src/stockflow_jobs/store.py`.

### D2. Redis is the queue and the chart cache

Accepted. One Redis does both.

- **Only PNG and SVG charts are cached.** Measured on the epidemic example: a PNG takes 120 to 460 ms
  and charts are drawn one at a time; results load and serialise in about 30 ms. Reports take 160 to
  280 ms but are 5 to 7 MB each, too large to be worth it.
- Results never change, so entries need no invalidation. They expire after a day.
- `volatile-lru` evicts only keys with an expiry. A full cache can therefore never delete the queue.
- A failing cache is ignored. A failing queue gives a 503, and no run is created.
- **Progress stays in SQLite.** It works there already, and a second place for the state of a run
  could disagree with the first.

### D3. Celery workers, with a local mode that needs nothing

Accepted. One variable decides: with `STOCKFLOW_REDIS_URL`, runs go to Celery workers and charts are
cached. Without it, the API uses its own process pool, as before.

- *Why keep the local mode:* development and small installations need no Redis, and Celery does not
  support Windows officially (our worker runs there one task at a time, for development).
- *Cost:* two runners. They share the code that executes a run (`stockflow_jobs.execution`) and the
  functional tests run against both.
- A message contains only the id of the run. Claiming a run is one atomic update, so a message that
  arrives twice does nothing. That makes late acknowledgement and sending again safe.
- A worker reserves only the runs it executes (late acknowledgement, prefetch of one). A long run
  never holds back one that another worker could start.
- Workers report life every 10 s. The API fails a run after 60 s of silence. Runs are **not** repeated
  automatically: one that exhausts the memory would take down worker after worker.

### D4. The worker is a separate service

Accepted. `apps/worker` has its own image and no web framework. `docker compose up -d --scale worker=3`
adds containers; `STOCKFLOW_WORKERS` sets the runs in each. What it shares with the API is a package,
`packages/jobs`, so neither application depends on the other.

### D5. Flower is a separate service

Accepted. It only needs the address of Redis. It is published on `127.0.0.1`. Without a login it shows
the queue but refuses to control it (its API answers 401); `FLOWER_BASIC_AUTH=user:password` adds one.

### D6. The root Compose file runs everything

Accepted. `docker compose up --build` starts Redis, API, worker, Flower and frontend. Each service
also has a file of its own: the backend and the frontend run alone; the worker and Flower attach to a
running stack.

## Tests

### D7. Three layers of tests

Accepted.

| Layer | Where | Rule |
|---|---|---|
| Unit | `packages/*/tests`, `apps/worker/tests`, `apps/backend/tests/unit`, `apps/frontend/tests/unit` | Redis, Celery, the process pool and the network are mocked. Python mocks use `create_autospec`, so a call with a wrong signature fails |
| Interface | `tests/` | Every public signature equals the recorded one, implementations match their protocol, `api.md` lists exactly the routes |
| Functional | `apps/backend/tests/functional` | Only HTTP, against real processes, for the local mode and for the queue. Also against any address: `STOCKFLOW_TEST_URL` |

- **SQLite is not mocked** in the tests of the store: its SQL is what they test. Everywhere else the
  store is mocked.
- Functional tests imitate Redis with fakeredis over TCP, so they need no Docker. With
  `STOCKFLOW_TEST_REDIS_URL` they use a real one.
- The interface has no browser tests yet. The API comes first; tests of the interface
  will be a separate suite.

## Earlier decisions

| Decision | Reason | Consequence |
|---|---|---|
| The engine is a library, not a service | The command line and the API must give the same numbers | It lives in `packages/` |
| Generate Python code from a checked syntax tree. *Extended on 2026-12-23 by D8* | A small model runs in milliseconds, with no compiler to install | The generator is the only place that builds code; see its safety rules |
| Two code versions: plain floats and NumPy. *Now a third, machine code (D8), which runs all batches* | Floats are fastest for one short run, machine code for the rest | Tests compare them |
| Arrays expand into scalars | One solver, one naming scheme (`pop[north]`) | Very large arrays are refused (20,000 variables) |
| Processes instead of threads for runs | Simulations hold the interpreter lock | Starting one takes seconds, so they start with the server |
| The browser talks to one origin; the frontend proxies the API | No CORS, and no public port for the API | The proxy must not buffer events |
| No compatibility with Vensim, but a converter | The format is free to be better | See [vensim.md](vensim.md) for what is not converted |

Replaced: "SQLite and files instead of a queue: one container, nothing to operate" by D2 and D3. It is
still true for the local mode.

## Open

| Question | Matters when |
|---|---|
| Users and permissions. *Out of scope for now* | Several people use one installation, or it is reachable from outside. There is no login today |
| Checking the Julia, R and MATLAB exports | `scripts/check_exports.py` compares them with the engine. It has only run for Python so far |
| Automatic deletion of old runs. *Out of scope for now* | The disk fills; runs are kept until somebody deletes them |
| Separate queues for short and long runs. *Out of scope for now* | Quick simulations wait behind long optimisations in spite of more workers |
| First run of the stack with Docker, see *Checks* in the [runbook](../RUNBOOK.md#checks) | Before anybody relies on Docker: no image was built and Compose never ran on the development machine |
