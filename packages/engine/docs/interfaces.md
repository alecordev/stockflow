# Interfaces between the engine modules

The shapes of payloads are those of `apps/backend/docs/api.md`; the document format is
`docs/model-format.md`; types are in `schema.py`.

## Core: `modules`, `compiler`, `native`, `simulate`

```python
modules.flatten(model: Model) -> Model
# No templates or modules remain; `upper.water` in expressions is now `upper_water`.

compile_model(model: Model) -> CompiledModel       # flattens first
CompiledModel.source: Model                        # as written; .model is the flat one
CompiledModel.nodes[id].kind                       # new kind "hybrid": outputs of agents and processes

run(compiled, overrides=None, *, time=None, seed=None, name="base", title="", progress=None,
    include_hidden=False) -> SimulationResult
run_batch(compiled, samples: Mapping[str, np.ndarray], outputs: Sequence[str], *, time=None, seed=None,
    progress=None, futures=None) -> tuple[np.ndarray, np.ndarray]   # times, values[time, output, run]; failed runs hold NaN or inf

with_decisions(compiled, decisions: Mapping[str, Sequence[Sequence[float]]], overrides=None) -> CompiledModel
warm_up() -> None                                  # load the compiled time loop
```

`run_batch` is the only way to evaluate many parameter sets. It picks the fastest engine by itself, so
callers pass whole populations of parameters and never loop over `run`.

## `hybrid`: agents and processes

```python
class Group(Protocol):                 # one population or process during one run
    def start(self, values: Sequence[float], rng: np.random.Generator) -> tuple[float, ...]
    def step(self, values: Sequence[float], t: float) -> tuple[float, ...]

@dataclass
class GroupPlan:                       # checked once per model
    owner: str
    outputs: tuple[str, ...]           # ids in the order of Model.hybrid_outputs()
    start_reads: tuple[str, ...]       # ids of model quantities that `start` receives, in order
    reads: tuple[str, ...]             # the same for `step`
    def create(self, t0: float, t1: float, dt: float) -> Group

plan_groups(model: Model, dims_of: Mapping[str, list[str]]) -> tuple[list[GroupPlan], list[Issue]]
```

`model` is flat. Ids are scalar (`pop[north]`). `start` returns the outputs at the initial time. `step(values, t)`
receives the values at `t`, moves the group from `t` to `t + dt` and returns the outputs at `t + dt`.
`reads` never contains `time`, `time_step`, `initial_time`, `final_time`, `pi`: the group knows them.

## `symbolic`, `exporters`, `dominance`

```python
symbolic.to_sympy(node: ast.expr, symbol: Callable[[str], sympy.Expr]) -> sympy.Expr
symbolic.equations(compiled) -> list[dict[str, str]]                       # Equation[]
symbolic.equilibria(compiled, overrides: Mapping[str, float] | None = None) -> dict[str, Any]   # Equilibria
symbolic.import_latex(text: str, name: str = "imported") -> Model
exporters.TARGETS: dict[str, str]                                          # target -> file extension
exporters.export_model(compiled, target: str) -> str
dominance.loop_scores(compiled, overrides=None, *, time: TimeSpec | None = None, seed: int | None = None,
    max_points: int = 400) -> dict[str, Any]                                # Loops
dominance.causes(compiled, variable: str, start: float, stop: float, overrides=None, *, time=None,
    seed=None) -> dict[str, Any]                                            # Causes
```

Errors that the user can solve are `ModelError`. Import SymPy inside functions: loading it takes long.

## `analysis`, `decisions`, `results`

```python
analysis.run_sensitivity(...)                      # SensitivityResult gains `sobol: dict[str, pd.DataFrame] | None`
decisions.run_calibration(compiled, spec: CalibrationSpec, overrides=None, *, time=None, seed=None, progress=None) -> CalibrationResult
decisions.run_policy(compiled, spec: PolicySpec, overrides=None, *, time=None, seed=None, progress=None) -> PolicyResult
decisions.run_tests(compiled, overrides=None, *, time=None, seed=None, progress=None) -> TestReport
results.from_calibration(compiled, result) -> RunOutput        # and from_policy, from_tests
```

## `dates`, `tables`: calendar and measured data

```python
dates.labels(times: Iterable[float], origin: str, unit: str) -> list[str] | None    # ISO dates
dates.to_time(moment: datetime, origin: str, unit: str) -> float                    # and to_date, parse_date
# TimeSpec.origin: str | None. The compiled model holds numbers only: use DataSeries.numbers for its times.

tables.preview(content: bytes, filename: str, sheet: str | None = None) -> dict[str, Any]         # DataPreview
tables.import_data(source: str, format: Format, content: bytes, filename: str,
    options: ImportOptions) -> dict[str, Any]                                                      # DataImport
```

`ImportOptions` is a Pydantic model in `tables`; its fields are those of the contract of the API.

## Studies: `forecast`, `discovery`, `information`, `continuation`

```python
forecast.run_forecast(compiled, spec: ForecastSpec, overrides=None, *, time=None, seed=None, progress=None) -> ForecastResult
discovery.run_discovery(compiled, spec: DiscoverySpec, overrides=None, *, time=None, seed=None, progress=None) -> DiscoveryResult
information.run_information(compiled, spec: InformationSpec, overrides=None, *, time=None, seed=None, progress=None) -> InformationResult
results.from_forecast(compiled, result) -> RunOutput        # and from_discovery, from_information
continuation.tipping_points(compiled, parameter: str, low: float, high: float, overrides=None, *,
    cycles: bool = True, seconds: float = 10) -> dict[str, Any]                                    # Tipping
```

## `standalone`: pages that need no server

```python
exporters.export_model(compiled, "javascript") -> str       # defines `const stockflow = {...}`, see the module
standalone.model_page(compiled, theme: Theme | None = None) -> str       # one HTML file: sliders and charts
standalone.story_page(title: str, description: str, blocks: Sequence[StoryPart], theme=None) -> str

@dataclass
class StoryPart:                    # a block of a story with what it shows
    block: dict[str, Any]           # as in the contract of the API
    compiled: CompiledModel | None  # the model as it was executed
    output: RunOutput | None
```

## `documents`: reports as PDF and Word

```python
documents.available() -> list[DocumentFormat]               # "pdf", "docx": what the installed programs allow
documents.pictures(output: RunOutput, format: DocumentFormat) -> list[bytes]        # the charts, for write_document
documents.write_document(output, format, charts: Sequence[bytes], equations=None, timeout: float = 120) -> bytes
documents.stop() -> None                                    # ends report programs that still run
```
