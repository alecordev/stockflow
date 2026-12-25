# Stockflow

[![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache_2.0-blue.svg)](LICENSE)

An open system-dynamics platform built on plain configuration files. Describe stocks, flows and feedback in YAML,
TOML or JSON. Simulate, compare scenarios, run sensitivity analyses and optimise policies from the command line,
from Python, or in the browser.

![An outbreak model: the diagram during playback, with the results of three scenarios](docs/images/results.png)

> **Status: early (0.1).** The engine, the API and the interface are tested, but the model format and the API may still
> change. The Docker images and Compose files, a real Redis, and the exported Julia, R and MATLAB programs **have not been
> tried yet**; the interface was checked in Chromium only. There is **no login**: keep it on your own machine or behind a
> proxy that authenticates, see [Security](SECURITY.md).

- **Models:** stocks and flows, arrays, flows between regions, reusable modules, delays, rules that react to the
  state, agents in networks, queues and resources, stochastic differential equations; explicit, adaptive and
  implicit solvers; calendar dates.
- **Understanding:** live sliders, animated playback, loop dominance over time, causes of a change,
  equilibria and their stability, typeset equations.
- **Data:** measurements from CSV and Excel, Bayesian calibration, and checks whether the model would have
  predicted what happened.
- **Decisions:** Monte Carlo and Sobol sensitivity, optimisation, trade-offs between several goals over uncertain
  futures, scenario discovery, tipping points, value of information, automatic model tests.
- **Reports:** as web page, PDF and Word, with charts and typeset equations.
- **Sharing:** stories with charts and live sliders, dashboards, animated maps, and pages with sliders that work
  without a server.
- **Exchange:** Vensim import, LaTeX import, export to LaTeX, Python, JavaScript, Julia, MATLAB
  and R.

| Part | What it is |
|---|---|
| [`packages/engine`](packages/engine) | Python library and `stockflow` command: model format, solvers, analysis, charts, converters |
| [`packages/jobs`](packages/jobs) | What the API and the workers share: storage, execution, queue |
| [`apps/backend`](apps/backend) | FastAPI service: model library, background runs, live progress, results, reports, stories |
| [`apps/worker`](apps/worker) | Celery worker that executes runs; scales on its own |
| [`apps/flower`](apps/flower) | Flower, the monitor of the queue |
| [`apps/frontend`](apps/frontend) | Next.js application: visual editor, live simulation, runs, animated playback, stories, maps, light and dark themes |
| [`examples`](examples) | Seventeen models, from compound interest to an outbreak with adaptive measures |

## Start

You need [uv](https://docs.astral.sh/uv/), which also installs Python 3.13 if it is missing.

```sh
git clone https://github.com/alecordev/stockflow.git && cd stockflow
uv sync
uv run stockflow run examples/epidemic.yaml     # data, charts and report in runs/epidemic
```

The whole platform with Docker (not tried yet, see Status):

```sh
docker compose up --build                       # http://localhost:3000, queue: http://localhost:5555
docker compose up -d --scale worker=3           # more simultaneous runs
```

Without Docker (Node 22 or later), in two terminals. The API then executes runs itself and needs
neither Redis nor workers:

```sh
uv run stockflow-api                            # http://localhost:8000/docs
cd apps/frontend && npm ci && npm run dev       # http://localhost:3000
```

## A model

```yaml
version: 1
name: coffee
time: {stop: 60, step: 0.5, unit: minute}
constants:
  room: 20
  cooling_time: {value: 15, range: [5, 60, 1]}
stocks:
  temperature: {initial: 90, outflows: [cooling]}
flows:
  cooling: (temperature - room) / cooling_time
scenarios:
  thermos: {set: {cooling_time: 60}}
```

## Ask more of a model

```sh
uv run stockflow import-data model.yaml cases.csv --time week --series cases=reported   # measurements
uv run stockflow forecast examples/outbreak-response.yaml          # would it have predicted its data?
uv run stockflow discover examples/outbreak-response.yaml          # when does it go wrong?
uv run stockflow tipping examples/shallow-lake.yaml phosphorus_inflow 0 0.4             # no way back?
uv run stockflow information examples/outbreak-response.yaml       # what is worth measuring?
uv run stockflow export examples/epidemic.yaml html -o epidemic.html                    # a page to send
```

A run also becomes a report to print or edit: `uv run stockflow document runs/epidemic -f pdf --model examples/epidemic.yaml`, or
`-f docx`. This needs [Pandoc and XeLaTeX](RUNBOOK.md#run), which the Docker image contains.

The [guides](docs/README.md) explain how to read the answers.

## Bring a Vensim model

```sh
uv run stockflow convert "model.mdl" -o model.yaml
```

Diagram positions, units, documentation and slider ranges are kept. Anything that cannot be
converted is reported. See [Vensim comparison](docs/vensim.md) for coverage and how it was checked.

## Documentation

- **[All documentation](docs/README.md)**, with guides for data, forecasts, rules, maps, analysis and sharing
- [Model format](docs/model-format.md), [architecture](docs/architecture.md) and
  [decisions](docs/decisions.md)
- [Vensim comparison and conversion](docs/vensim.md)
- [Runbook](RUNBOOK.md): deploy, configure, back up, troubleshoot
- [REST API](apps/backend/docs/api.md)
- [Changelog](CHANGELOG.md)

## Contribute

Bug reports, models and code are welcome: see [Contributing](CONTRIBUTING.md), the
[code of conduct](CODE_OF_CONDUCT.md) and, for vulnerabilities, [Security](SECURITY.md).

## Licence

[Apache License 2.0](LICENSE). Your models and results are yours. Software of others: [notices](THIRD_PARTY_NOTICES.md).

Stockflow is an independent project. It is not affiliated with, or endorsed by, Ventana Systems, whose trademark is
Vensim, nor by the makers of other products named here.
