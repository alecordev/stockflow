# REST API contract

Base path `/api/v1`. JSON everywhere; interactive docs at `/docs`. Errors are
`{"detail": string | ValidationIssue[]}` with a 4xx/5xx status. 403 for a host name that is not
allowed (`STOCKFLOW_ALLOWED_HOSTS`) and for changes that another website asks for. 413 for a
request larger than `STOCKFLOW_MAX_UPLOAD_BYTES` plus 10 MB. 503 when too many requests wait for a
slow computation or a drawing. 404 also when somebody deletes the object while a request works on it.

## Types

```ts
type ValidationIssue = { path: string; message: string }          // path e.g. "flows.births"
type Kind = "constant" | "stock" | "flow" | "auxiliary" | "lookup" | "data" | "agent" | "process"
type ModelSummary = { id: string; name: string; title: string; description: string; tags: string[];
  builtin: boolean; format: "yaml"|"toml"|"json"; created_at: string; updated_at: string;
  counts: { stocks: number; flows: number; auxiliaries: number; constants: number; lookups: number } }
type ModelDetail = ModelSummary & { source: string;     // document text as written
  definition: object;                                   // parsed document, see docs/model-format.md
  problems: ValidationIssue[] }                         // why this version refuses the text; `definition` is then {}
type RunKind = "simulate" | "sensitivity" | "optimize" | "calibrate" | "policy" | "test"
  | "forecast" | "discover" | "information"
type RunStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled"
type Run = { id: string; model_id: string; model_title: string; kind: RunKind; name: string;
  status: RunStatus; progress: number /*0..1*/; message: string; error: string | null;
  request: object; created_at: string; started_at: string|null; finished_at: string|null;
  duration_ms: number|null }
type Variable = { id: string; label: string; unit: string; kind: Kind; doc: string }
type Stats = { initial: number; final: number; min: number; max: number; mean: number }
type Dataset = { name: string; title: string; parameters: Record<string, number>;
  series: Record<string, (number|null)[]>; summary: Record<string, Stats> }
type ChartSpec = { id: string; title: string; kind: "line"|"area"|"stacked"|"phase"; x: string; y: string[] }
type ResultBase = { model: { name: string; title: string; description: string };
  time: { unit: string; values: number[];
    dates: string[] | null };                           // ISO dates of `values`, when the model has time.origin
  variables: Variable[]; charts: ChartSpec[];
  maps: MapSpec[] }                                     // maps of the model whose variables are in the result
type MapSpec = { id: string; title: string; dimension: string; coordinates: "geographic" | "plane";
  places: { name: string; label: string; x: number; y: number; shape: [number, number][][];
    color: string; size: string | null }[];             // color, size: ids of variables
  color: string; size: string | null; unit: string;     // color: the variable, without element
  flows: { from: string; to: string; variable: string }[]; flow_unit: string }
type SimulateResult = ResultBase & { kind: "simulate"; datasets: Dataset[] }
type Band = { p05: number[]; p25: number[]; p50: number[]; p75: number[]; p95: number[]; mean: number[] }
type SensitivityResult = ResultBase & { kind: "sensitivity"; runs: number; failed_runs: number;
  bands: Record<string, Band>; samples: { parameters: Record<string, number[]>; finals: Record<string, number[]> };
  influence: Record<string, Record<string, number>>; // output -> parameter -> rank correlation -1..1
  sobol: Record<string, Record<string, Sobol>> | null }  // output -> parameter; null for monte_carlo
type Sobol = { first: number; first_low: number; first_high: number;   // share of variance, alone
  total: number; total_low: number; total_high: number }               // with interactions; 95% intervals
type CalibrateResult = ResultBase & { kind: "calibrate"; evaluations: number; acceptance: number;
  parameters: Record<string, { mean: number; sd: number; p05: number; p50: number; p95: number;
    best: number; before: number; rhat: number; ess: number }>;  // trust when rhat < 1.05, ess > 200
  converged: boolean;
  samples: Record<string, number[]>;                    // draws from the posterior, at most 2000
  observations: { variable: string; data: string; points: [number, number][] }[];   // [time, measured value]
  bands: Record<string, Band>;                          // observed variables, over the posterior
  datasets: Dataset[] }                                 // "base" and "best"
type PolicyResult = ResultBase & { kind: "policy"; evaluations: number; futures: number; measure: string;
  objectives: { label: string; variable: string; goal: "maximize"|"minimize"; reduce: string }[];
  baseline: number[];                                   // objectives with the constants of the model
  front: { parameters: Record<string, number>; objectives: number[] }[];  // best compromises
  feasible: boolean;                                    // false: nothing met the constraints
  balanced: number;                                     // index in front of a middle choice
  datasets: Dataset[] }                                 // "base" and "balanced"
type TestResult = ResultBase & { kind: "test"; passed: number; failed: number;
  tests: { name: string; title: string; automatic: boolean; passed: boolean; message: string;
    time: number | null }[] }                           // time of the first violation
type OptimizeResult = ResultBase & { kind: "optimize"; goal: "maximize"|"minimize"|"fit"; variable: string;
  best: { value: number; parameters: Record<string, number> }; baseline: number; evaluations: number;
  history: { evaluation: number; value: number; best: number }[];
  datasets: Dataset[] }  // "base" and "optimized"
type ForecastResult = ResultBase & { kind: "forecast"; calibration: string;
  checks: { from: number; to: number; converged: boolean;               // data up to `from` were used
    parameters: Record<string, { p05: number; p50: number; p95: number }>;
    forecasts: { variable: string; data: string;
      bands: Band;                                      // with the measurement error; same times as the result
      points: { time: number; value: number; seen: boolean }[];         // seen: used for calibration
      score: Score | null }[] }[];                      // null: no data after the cutoff
  scores: { variable: string; data: string; score: Score }[];           // over all checks
  warnings: string[] }                                  // why the scores may flatter or mislead
type Score = { points: number; rmse: number; mae: number; bias: number; crps: number;
  coverage_50: number; coverage_90: number;             // share of points inside the bands: near 0.5 and 0.9
  naive_rmse: number;                                   // of "stays at the last measured value"
  skill: number | null }                                // null: "no change" was exact; 1 - rmse / naive_rmse: above 0 beats it
type DiscoverResult = ResultBase & { kind: "discover"; runs: number; failed_runs: number;
  outcome: { variable: string; label: string; reduce: string; min: number|null; max: number|null };
  of_interest: number;                                  // number of runs
  boxes: { limits: Record<string, { min: number|null; max: number|null; p_value: number }>;
    coverage: number; density: number; mass: number; runs: number }[];  // best first; may be empty
  // coverage: share of all cases of interest inside; density: share of the runs inside that are of interest
  path: { coverage: number; density: number; restricted: number }[];    // trade-off of the first box
  importance: Record<string, number>;                   // 0..1, adds up to 1
  samples: { parameters: Record<string, number[]>; outcome: number[]; of_interest: boolean[] } }
type InformationResult = ResultBase & { kind: "information"; runs: number; failed_runs: number;
  objective: { variable: string; label: string; unit: string; goal: "maximize"|"minimize"; reduce: string };
  options: { name: string; title: string; mean: number; p05: number; p95: number;
    best_share: number }[];                             // how often this option is the best one
  chosen: string;                                       // the best without more information
  perfect: number;                                      // value of knowing everything, in the unit of the objective
  parameters: Record<string, { value: number; low: number; high: number;  // of knowing this one; 95% interval
    share: number }>;                                   // of `perfect`
  curves: Record<string, { x: number[]; options: Record<string, number[]> }> } // expected objective by value
```

## Endpoints

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/health` | | `{status:"ok", version}`: the process answers |
| GET | `/ready` | | `{ready, database, queue:"local"\|"celery", redis: boolean\|null, documents: ("pdf"\|"docx")[]}`; 503 when `ready` is false |
| GET | `/models` | | `ModelSummary[]` (bundled examples have `builtin: true`, read-only) |
| POST | `/models` | `{source, format}` | 201 `ModelDetail`; 422 `ValidationIssue[]` |
| GET | `/models/{id}` | | `ModelDetail` |
| PUT | `/models/{id}` | `{source, format}` | `ModelDetail`; 403 if builtin |
| DELETE | `/models/{id}` | | 204; also deletes its runs; 409 while a story shows one |
| GET | `/models/{id}/versions` | | `Version[]`, newest first; one per saved change |
| GET | `/models/{id}/versions/{number}` | | `Version & {source}` |
| POST | `/models/{id}/versions/{number}/restore` | | `ModelDetail`; saves the old text as a new version |
| GET | `/models/{id}/equations` | | `{equations: Equation[]}` |
| GET | `/models/{id}/equilibria` | `?overrides=` JSON object | `Equilibria`; 422 if the model has no steady meaning |
| GET | `/models/{id}/export/{target}` | target: `latex`, `python`, `julia`, `matlab`, `r`, `javascript`, `html` (a page with sliders that needs no server) | download; 422 if a feature has no equivalent |
| POST | `/models/live` | `LiveRequest` | `SimulateResult` at once, nothing is stored; 413 if it takes too long: start a run |
| POST | `/models/patch` | `{source, format, definition}` | `{source, format}`: the text with the changes of `definition`, keeping comments |
| POST | `/models/data/preview` | multipart `file` (.csv, .tsv, .txt, .xlsx), form `sheet?` | `DataPreview`; nothing is stored; 413 if too large |
| POST | `/models/data/import` | multipart `file`, form `body`: JSON `{source, format, options: ImportOptions}` | `DataImport`: the text with the new series; nothing is stored |
| GET | `/models/{id}/tipping` | `?parameter=&from=&to=&overrides=&cycles=true` | `Tipping`; 422 like `equilibria` |
| POST | `/models/import/latex` | `{text, name?}` | like `/models/import/vensim` |
| POST | `/models/{id}/duplicate` | | 201 `ModelDetail` |
| POST | `/models/validate` | `{source, format}` | `{valid, errors: ValidationIssue[], warnings: ValidationIssue[]}` (always 200) |
| POST | `/models/import/vensim` | multipart `file` (.mdl) | `{source, format:"yaml", warnings: string[]}` (not saved); 413 if too large |
| GET | `/models/{id}/graph` | | `Graph` |
| POST | `/runs` | `RunRequest` | 202 `Run`; 422 if it does not fit the model; 429 when the queue is full; 503 when the queue cannot be reached (no run is created) |
| GET | `/runs` | `?model_id=&limit=50` | `Run[]`, newest first |
| GET | `/runs/{id}` | | `Run` |
| GET | `/stories` | | `StorySummary[]`, last changed first |
| POST | `/stories` | `StoryBody` | 201 `Story`; 422 if a block does not fit its run |
| GET | `/stories/{id}` | | `Story` |
| PUT | `/stories/{id}` | `StoryBody` | `Story` |
| DELETE | `/stories/{id}` | | 204 |
| GET | `/stories/{id}/export.html` | `?theme=light\|dark` | download: one file that needs no server |
| POST | `/runs/{id}/cancel` | | `Run` |
| DELETE | `/runs/{id}` | | 204; 409 while it is active or shown in a story |
| GET | `/runs/{id}/source` | | `{source, format, definition, graph: Graph}` of the model as it was executed; 422 if this version refuses the text |
| GET | `/runs/{id}/loops` | `?dataset=base` | `Loops`; 409 unless it is a finished simulation |
| GET | `/runs/{id}/causes` | `?variable=&from=&to=&dataset=base` | `Causes`; the same |
| GET | `/runs/{id}/events` | | SSE: `event: run`, `data: Run` on each change; closes after a terminal status |
| GET | `/runs/{id}/results` | `?variables=a,b&max_points=800` | result by `kind`; 409 until succeeded |
| GET | `/runs/{id}/charts/{chart_id}.{png,svg,html}` | `?theme=light\|dark&engine=matplotlib\|seaborn` | rendered chart (html is Plotly) |
| GET | `/runs/{id}/report.{format}` | `format`: `pdf`, `docx` | the report as a file; 501 when Pandoc or LaTeX is not installed (see `documents` in `/ready`) |
| GET | `/runs/{id}/report.html` | `?theme=light\|dark` | standalone interactive report |
| GET | `/runs/{id}/export.{csv,parquet,json}` | | download; 413 for JSON with more than 5,000,000 values |

```ts
type Graph = {
  nodes: { id: string; label: string; kind: Kind; unit: string; doc: string; equation: string;
           x: number | null; y: number | null }[];
  edges: { source: string; target: string; type: "flow"|"influence"; polarity: "+"|"-"|"?" }[];
  // type "flow": inflow edges go flow -> stock, outflow edges go stock -> flow
  loops: { nodes: string[]; polarity: "R"|"B"|"?" }[] }

type RunRequest = {
  model_id: string; kind: RunKind; name?: string;
  scenarios?: string[];                       // simulate: names incl. "base"; default ["base"]
  overrides?: Record<string, number>;         // constants applied on top, e.g. {"predation": 0.02}
  time?: { start?: number; stop?: number; step?: number; save_step?: number; method?: string };
  seed?: number;
  decisions?: LiveRequest["decisions"];        // simulate only, and only with the scenario "base"
  sensitivity?: string | SensitivitySpec;     // name defined in the model, or an inline spec
  optimization?: string | OptimizationSpec;   // same; spec shapes are in docs/model-format.md
  calibration?: string | CalibrationSpec; policy?: string | PolicySpec;
  forecast?: string | ForecastSpec; discovery?: string | DiscoverySpec; information?: string | InformationSpec }  // kind "test" needs neither

type Version = { number: number; created_at: string; title: string; format: string }
type Equation = { id: string; label: string; kind: Kind; unit: string; doc: string;
  text: string; latex: string }                         // latex: "\\frac{d}{dt} S = ..." for stocks
type LiveRequest = { source: string; format: string; scenarios?: string[];
  overrides?: Record<string, number>; time?: RunRequest["time"]; variables?: string[]; max_points?: number;
  decisions?: Record<string, [number, number][]> }
  // decisions: constant (without dimensions) -> [time, value] pairs. It keeps the value of the model, or of
  // overrides, until the first time. For games: send all decisions so far, with time.stop = "now"
type Equilibria = { points: { values: Record<string, number>;   // stocks
  stability: "stable" | "unstable" | "saddle" | "neutral";
  oscillating: boolean; period: number | null;
  eigenvalues: { real: number; imaginary: number }[]; exact: Record<string, string> | null }[];
  message: string }                                     // exact: LaTeX, when it can be solved
type Loops = { time: { unit: string; values: number[] };
  loops: { id: string; nodes: string[]; polarity: "R"|"B"|"?"; scores: number[]; share: number }[];
  // scores: signed share of the total loop strength at each time (-1..1); share: mean of |scores|
  complete: boolean }                                   // false: only the strongest of many loops
type Causes = { variable: string; from: number; to: number; before: number; after: number;
  causes: { id: string; label: string; before: number; after: number; contribution: number }[];
  other: number }                                       // contributions + other = after - before
type Tipping = { parameter: string; from: number; to: number; stocks: string[];
  branches: { parameter: number[]; values: Record<string, number[]>;    // stocks along the branch
    stability: ("stable" | "unstable" | "saddle" | "neutral")[] }[];
  points: { kind: "fold" | "hopf" | "branch"; parameter: number; values: Record<string, number>;
    message: string }[];                                // where the behaviour changes, by parameter
  cycles: { parameter: number[]; low: Record<string, number[]>; high: Record<string, number[]> } | null;
  complete: boolean; message: string }                  // complete false: stopped by the time limit

type DataPreview = { sheets: string[]; sheet: string | null; rows: number;
  columns: { name: string; kind: "number" | "date" | "text"; missing: number; examples: string[];
    values: string[] | null }[];                        // values: the different texts, when at most 50
  preview: (string | null)[][];                         // first 20 rows
  suggestion: { time: string | null; series: string[] };
  warnings: string[] }                                  // guesses to check: order of dates, decimal marks
type ImportOptions = { sheet?: string | null;
  time: string;                                         // column with numbers or dates
  origin?: string | null;                               // sets time.origin when the model has none
  unit?: string | null;                                 // sets time.unit when the model has none
  series: { column: string; name: string; label?: string; unit?: string;
    factor?: number; offset?: number;                   // stored value = column * factor + offset
    mode?: "linear" | "hold" | "extrapolate"; split_value?: string | null }[];
  split?: string | null;                                // long tables: column whose text picks the series
  missing?: "skip" | "zero" | "error";                  // default skip
  duplicates?: "error" | "mean" | "sum" | "first" | "last" }  // several rows with the same time; default error
type DataImport = { source: string; format: string;
  series: { name: string; points: number; skipped: number; first: number; last: number;
    minimum: number; maximum: number; replaced: boolean }[]; warnings: string[] }

type StoryBody = { title: string; description?: string; blocks: Block[] }     // at most 100 blocks
type Block =
  | { kind: "text"; markdown: string }
  | { kind: "chart"; run_id: string; chart: string | null; variables: string[];  // a chart id, or variables
      datasets: string[]; caption: string }             // datasets []: all; only runs of kind simulate
  | { kind: "numbers"; run_id: string; variables: string[]; dataset: string; caption: string }
  | { kind: "sliders"; run_id: string; constants: string[]; variables: string[]; caption: string }
  | { kind: "map"; run_id: string; map: string; dataset: string; caption: string }
  | { kind: "diagram"; run_id: string; caption: string }
type StorySummary = { id: string; title: string; description: string; blocks: number;
  created_at: string; updated_at: string }
type Story = { id: string; title: string; description: string; blocks: Block[];
  created_at: string; updated_at: string;
  runs: Record<string, Run> }                           // those that the blocks show
```
`color` and `size` of a map may be constants: their values are then in `datasets[].parameters`.
A block shows the run and the model text stored with it, so later edits of the model never change a story.
Bodies with unknown fields are rejected with 422. `overrides` apply to every kind of run (sampled or
searched parameters take precedence) and accept array elements such as `jobs[highlands]`.
With `overrides` present, `simulate` adds a dataset named `custom` holding the overridden run
next to the requested scenarios.
