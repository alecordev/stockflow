/** Typed client for the Stockflow REST API. Every call goes to same-origin /api/v1. */

export type ValidationIssue = { path: string; message: string };
export type Kind = "constant" | "stock" | "flow" | "auxiliary" | "lookup" | "data" | "agent" | "process";
export type SourceFormat = "yaml" | "toml" | "json";
export type ModelSummary = {
  id: string;
  name: string;
  title: string;
  description: string;
  tags: string[];
  builtin: boolean;
  format: SourceFormat;
  created_at: string;
  updated_at: string;
  counts: { stocks: number; flows: number; auxiliaries: number; constants: number; lookups: number };
};
export type Definition = Record<string, unknown>;
export type ModelDetail = ModelSummary & { source: string; definition: Definition; problems: ValidationIssue[] };
export type RunKind =
  | "simulate"
  | "sensitivity"
  | "optimize"
  | "calibrate"
  | "policy"
  | "test"
  | "forecast"
  | "discover"
  | "information";
export type RunStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type Run = {
  id: string;
  model_id: string;
  model_title: string;
  kind: RunKind;
  name: string;
  status: RunStatus;
  progress: number;
  message: string;
  error: string | null;
  request: Record<string, unknown>;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
};
export type Variable = { id: string; label: string; unit: string; kind: Kind; doc: string };
export type Stats = { initial: number; final: number; min: number; max: number; mean: number };
export type Series = (number | null)[];
export type Dataset = {
  name: string;
  title: string;
  parameters: Record<string, number>;
  series: Record<string, Series>;
  summary: Record<string, Stats>;
};
export type ChartKind = "line" | "area" | "stacked" | "phase";
export type ChartSpec = { id: string; title: string; kind: ChartKind; x: string; y: string[] };
export type MapSpec = {
  id: string;
  title: string;
  dimension: string;
  coordinates: "geographic" | "plane";
  /** `color` and `size` are ids of variables. */
  places: { name: string; label: string; x: number; y: number; shape: [number, number][][]; color: string; size: string | null }[];
  color: string;
  size: string | null;
  unit: string;
  flows: { from: string; to: string; variable: string }[];
  flow_unit: string;
};
export type ResultBase = {
  /** `dates` are ISO dates of `values`, when the model has a calendar. */
  time: { unit: string; values: number[]; dates: string[] | null };
  maps: MapSpec[];
  variables: Variable[];
  charts: ChartSpec[];
};
export type SimulateResult = ResultBase & { kind: "simulate"; datasets: Dataset[] };
export type Band = Record<"p05" | "p25" | "p50" | "p75" | "p95" | "mean", number[]>;
export type SensitivityResult = ResultBase & {
  kind: "sensitivity";
  runs: number;
  failed_runs: number;
  bands: Record<string, Band>;
  samples: { parameters: Record<string, number[]>; finals: Record<string, number[]> };
  influence: Record<string, Record<string, number>>;
  /** Output -> parameter; null (or absent in older results) for Monte Carlo. */
  sobol?: Record<string, Record<string, Sobol>> | null;
};
/** Shares of the variance with 95% intervals: alone (`first`) and with interactions (`total`). */
export type Sobol = {
  first: number;
  first_low: number;
  first_high: number;
  total: number;
  total_low: number;
  total_high: number;
};
export type PosteriorSummary = {
  mean: number;
  sd: number;
  p05: number;
  p50: number;
  p95: number;
  best: number;
  before: number;
  rhat: number;
  ess: number;
};
export type CalibrateResult = ResultBase & {
  kind: "calibrate";
  evaluations: number;
  acceptance: number;
  parameters: Record<string, PosteriorSummary>;
  converged: boolean;
  samples: Record<string, number[]>;
  /** `points` are `[time, measured value]`. */
  observations: { variable: string; data: string; points: [number, number][] }[];
  bands: Record<string, Band>;
  datasets: Dataset[];
};
export type PolicyObjective = { label: string; variable: string; goal: "maximize" | "minimize"; reduce: string };
export type PolicyPoint = { parameters: Record<string, number>; objectives: number[] };
export type PolicyResult = ResultBase & {
  kind: "policy";
  evaluations: number;
  futures: number;
  measure: string;
  objectives: PolicyObjective[];
  baseline: number[];
  front: PolicyPoint[];
  feasible: boolean;
  balanced: number;
  datasets: Dataset[];
};
export type TestOutcome = {
  name: string;
  title: string;
  automatic: boolean;
  passed: boolean;
  message: string;
  time: number | null;
};
export type TestResult = ResultBase & { kind: "test"; passed: number; failed: number; tests: TestOutcome[] };
export type OptimizeResult = ResultBase & {
  kind: "optimize";
  goal: "maximize" | "minimize" | "fit";
  variable: string;
  best: { value: number; parameters: Record<string, number> };
  baseline: number;
  evaluations: number;
  history: { evaluation: number; value: number; best: number }[];
  datasets: Dataset[];
};
export type SeriesResult = SimulateResult | OptimizeResult | CalibrateResult | PolicyResult;
export type Score = {
  points: number;
  rmse: number;
  mae: number;
  bias: number;
  crps: number;
  /** Share of the points inside the bands: near 0.5 and 0.9 for a good forecast. */
  coverage_50: number;
  coverage_90: number;
  naive_rmse: number;
  /** Above 0: better than "stays at the last measured value". */
  skill: number | null;
};
export type Forecast = {
  variable: string;
  data: string;
  bands: Band;
  points: { time: number; value: number; seen: boolean }[];
  score: Score | null;
};
export type ForecastCheck = {
  from: number;
  to: number;
  converged: boolean;
  parameters: Record<string, { p05: number; p50: number; p95: number }>;
  forecasts: Forecast[];
};
export type ForecastResult = ResultBase & {
  kind: "forecast";
  calibration: string;
  checks: ForecastCheck[];
  scores: { variable: string; data: string; score: Score }[];
  warnings: string[];
};
export type DiscoveryBox = {
  limits: Record<string, { min: number | null; max: number | null; p_value: number }>;
  coverage: number;
  density: number;
  mass: number;
  runs: number;
};
export type DiscoverResult = ResultBase & {
  kind: "discover";
  runs: number;
  failed_runs: number;
  outcome: { variable: string; label: string; reduce: string; min: number | null; max: number | null };
  of_interest: number;
  boxes: DiscoveryBox[];
  path: { coverage: number; density: number; restricted: number }[];
  importance: Record<string, number>;
  samples: { parameters: Record<string, number[]>; outcome: number[]; of_interest: boolean[] };
};
export type InformationResult = ResultBase & {
  kind: "information";
  runs: number;
  failed_runs: number;
  objective: { variable: string; label: string; unit: string; goal: "maximize" | "minimize"; reduce: string };
  options: { name: string; title: string; mean: number; p05: number; p95: number; best_share: number }[];
  chosen: string;
  perfect: number;
  parameters: Record<string, { value: number; low: number; high: number; share: number }>;
  curves: Record<string, { x: number[]; options: Record<string, number[]> }>;
};
export type RunResult = SeriesResult | SensitivityResult | TestResult | ForecastResult | DiscoverResult | InformationResult;

export type GraphNode = {
  id: string;
  label: string;
  kind: Kind;
  unit: string;
  doc: string;
  equation: string;
  x: number | null;
  y: number | null;
};
export type GraphEdge = {
  source: string;
  target: string;
  type: "flow" | "influence";
  polarity: "+" | "-" | "?";
};
export type GraphLoop = { nodes: string[]; polarity: "R" | "B" | "?" };
export type Graph = { nodes: GraphNode[]; edges: GraphEdge[]; loops: GraphLoop[] };

export type TimeOverrides = {
  start?: number;
  stop?: number;
  step?: number;
  save_step?: number;
  method?: string;
};
export type Distribution =
  | { distribution: "uniform"; min: number; max: number }
  | { distribution: "normal"; mean: number; sd: number; min?: number; max?: number }
  | { distribution: "lognormal"; mean: number; sd: number }
  | { distribution: "triangular"; min: number; mode: number; max: number };
export type SensitivitySpec = {
  method?: "monte_carlo" | "sobol";
  runs: number;
  sampling: "latin_hypercube" | "random";
  seed?: number;
  parameters: Record<string, Distribution>;
  outputs: string[];
};
export type OptimizationSpec = {
  goal: "maximize" | "minimize" | "fit";
  variable: string;
  reduce?: "final" | "mean" | "min" | "max" | "integral";
  data?: string;
  parameters: Record<string, [number, number]>;
  max_evaluations?: number;
};
export type Reduction = NonNullable<OptimizationSpec["reduce"]>;
export type CalibrationSpec = {
  observations: { variable: string; data: string; error?: "normal" | "lognormal"; sd?: number }[];
  parameters: Record<string, Distribution>;
  samples?: number;
  seed?: number;
};
export type PolicySpec = {
  objectives: { variable: string; goal: "maximize" | "minimize"; reduce?: Reduction; label?: string }[];
  constraints?: { variable: string; reduce?: Reduction; min?: number; max?: number }[];
  parameters: Record<string, [number, number]>;
  uncertain?: Record<string, Distribution>;
  futures?: number;
  measure?: "mean" | "worst" | "p10";
  population?: number;
  generations?: number;
  seed?: number;
};
export type ForecastSpec = { title?: string; calibration: string; cutoffs: (number | string)[]; horizon?: number };
export type DiscoverySpec = {
  title?: string;
  outcome: { variable: string; reduce?: Reduction; min?: number; max?: number };
  parameters: Record<string, Distribution>;
  set?: Record<string, number>;
  runs?: number;
  seed?: number;
};
export type InformationSpec = {
  title?: string;
  options: string[];
  objective: { variable: string; goal: "maximize" | "minimize"; reduce?: Reduction; label?: string };
  uncertain: Record<string, Distribution>;
  runs?: number;
  seed?: number;
};
export type RunRequest = {
  model_id: string;
  kind: RunKind;
  name?: string;
  scenarios?: string[];
  overrides?: Record<string, number>;
  time?: TimeOverrides;
  seed?: number;
  sensitivity?: string | SensitivitySpec;
  optimization?: string | OptimizationSpec;
  calibration?: string | CalibrationSpec;
  policy?: string | PolicySpec;
  forecast?: string | ForecastSpec;
  discovery?: string | DiscoverySpec;
  information?: string | InformationSpec;
  decisions?: Decisions;
};
/** Constant -> `[time, value]` pairs: values that change during the run. */
export type Decisions = Record<string, [number, number][]>;
export type Version = { number: number; created_at: string; title: string; format: SourceFormat };
export type VersionDetail = Version & { source: string };
export type Equation = {
  id: string;
  label: string;
  kind: Kind;
  unit: string;
  doc: string;
  text: string;
  latex: string;
};
export type LiveRequest = SourceDocument & {
  scenarios?: string[];
  overrides?: Record<string, number>;
  time?: TimeOverrides;
  variables?: string[];
  max_points?: number;
  decisions?: Decisions;
};
export type Stability = "stable" | "unstable" | "saddle" | "neutral";
export type Equilibrium = {
  values: Record<string, number>;
  stability: Stability;
  oscillating: boolean;
  period: number | null;
  eigenvalues: { real: number; imaginary: number }[];
  exact: Record<string, string> | null;
};
export type Equilibria = { points: Equilibrium[]; message: string };
export type LoopScore = { id: string; nodes: string[]; polarity: "R" | "B" | "?"; scores: number[]; share: number };
export type Loops = { time: { unit: string; values: number[] }; loops: LoopScore[]; complete: boolean };
export type Cause = { id: string; label: string; before: number; after: number; contribution: number };
export type Causes = {
  variable: string;
  from: number;
  to: number;
  before: number;
  after: number;
  causes: Cause[];
  other: number;
};
export type CausesQuery = { variable: string; from: number; to: number; dataset?: string };
export type Tipping = {
  parameter: string;
  from: number;
  to: number;
  stocks: string[];
  branches: { parameter: number[]; values: Record<string, number[]>; stability: Stability[] }[];
  points: { kind: "fold" | "hopf" | "branch"; parameter: number; values: Record<string, number>; message: string }[];
  cycles: { parameter: number[]; low: Record<string, number[]>; high: Record<string, number[]> } | null;
  complete: boolean;
  message: string;
};
export type TippingQuery = { parameter: string; from: number; to: number; overrides?: Record<string, number>; cycles?: boolean };
export type DataColumn = { name: string; kind: "number" | "date" | "text"; missing: number; examples: string[]; values: string[] | null };
export type DataPreview = {
  sheets: string[];
  sheet: string | null;
  rows: number;
  columns: DataColumn[];
  preview: (string | null)[][];
  suggestion: { time: string | null; series: string[] };
  warnings: string[];
};
export type ImportSeries = {
  column: string;
  name: string;
  label?: string;
  unit?: string;
  factor?: number;
  offset?: number;
  mode?: "linear" | "hold" | "extrapolate";
  split_value?: string | null;
};
export type ImportOptions = {
  sheet?: string | null;
  time: string;
  origin?: string | null;
  unit?: string | null;
  series: ImportSeries[];
  split?: string | null;
  missing?: "skip" | "zero" | "error";
  duplicates?: "error" | "mean" | "sum" | "first" | "last";
};
export type DataImport = SourceDocument & {
  series: {
    name: string;
    points: number;
    skipped: number;
    first: number;
    last: number;
    minimum: number;
    maximum: number;
    replaced: boolean;
  }[];
  warnings: string[];
};
export type Block =
  | { kind: "text"; markdown: string }
  | { kind: "chart"; run_id: string; chart: string | null; variables: string[]; datasets: string[]; caption: string }
  | { kind: "numbers"; run_id: string; variables: string[]; dataset: string; caption: string }
  | { kind: "sliders"; run_id: string; constants: string[]; variables: string[]; caption: string }
  | { kind: "map"; run_id: string; map: string; dataset: string; caption: string }
  | { kind: "diagram"; run_id: string; caption: string };
export type StoryBody = { title: string; description?: string; blocks: Block[] };
export type StorySummary = { id: string; title: string; description: string; blocks: number; created_at: string; updated_at: string };
export type Story = { id: string; title: string; description: string; blocks: Block[]; created_at: string; updated_at: string; runs: Record<string, Run> };
/** Files made by Pandoc and LaTeX; the server says which of them it can make. */
export type DocumentFormat = "pdf" | "docx";
export type Readiness = { ready: boolean; database: boolean; queue: "local" | "celery"; redis: boolean | null; documents: DocumentFormat[] };
export type ModelExport = "latex" | "python" | "julia" | "matlab" | "r" | "javascript" | "html";
export type ValidationReport = {
  valid: boolean;
  errors: ValidationIssue[];
  warnings: ValidationIssue[];
};
/** A converted document that is not saved yet, from Vensim or LaTeX. */
export type ImportedModel = { source: string; format: "yaml"; warnings: string[] };
export type ExportFormat = "csv" | "parquet" | "json";
export type ThemeName = "light" | "dark";

const BASE = "/api/v1";

export class ApiError extends Error {
  readonly status: number;
  readonly issues: ValidationIssue[];

  constructor(status: number, message: string, issues: ValidationIssue[] = []) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.issues = issues;
  }
}

/** Turns one entry of an error list into an issue; also understands FastAPI's `{loc, msg}`. */
function toIssue(entry: unknown): ValidationIssue | null {
  if (typeof entry === "string") return { path: "", message: entry };
  if (typeof entry !== "object" || entry === null) return null;
  const item = entry as Record<string, unknown>;
  if (typeof item.message === "string") {
    return { path: typeof item.path === "string" ? item.path : "", message: item.message };
  }
  if (typeof item.msg === "string") {
    const loc = Array.isArray(item.loc) ? item.loc.filter((part) => part !== "body") : [];
    return { path: loc.join("."), message: item.msg };
  }
  return null;
}

/** Builds an ApiError from a status and a raw response body, whatever its shape. */
export function parseApiError(status: number, body: string): ApiError {
  let detail: unknown;
  try {
    detail = (JSON.parse(body) as { detail?: unknown } | null)?.detail;
  } catch {
    detail = undefined;
  }
  if (typeof detail === "string" && detail) return new ApiError(status, detail);
  if (Array.isArray(detail)) {
    const issues = detail.map(toIssue).filter((issue) => issue !== null);
    if (issues.length > 0) {
      const [first] = issues;
      const lead = first!.path ? `${first!.path}: ${first!.message}` : first!.message;
      const rest = issues.length > 1 ? ` (and ${issues.length - 1} more)` : "";
      return new ApiError(status, lead + rest, issues);
    }
  }
  return new ApiError(status, `The server answered with status ${status}.`);
}

/** A live run refused for its size, not for wrong values. */
export function isTooLarge(error: unknown): boolean {
  return error instanceof ApiError && error.status === 413;
}

export function errorMessage(error: unknown): string {
  if (error instanceof Error) return error.message;
  return "Something unexpected happened.";
}

async function respond(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(BASE + path, init);
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new ApiError(0, "Could not reach the server. Check your connection and try again.");
  }
  if (!response.ok) throw parseApiError(response.status, await response.text());
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await respond(path, init);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function send<T>(method: "POST" | "PUT", path: string, body?: unknown, signal?: AbortSignal) {
  return request<T>(path, {
    method,
    signal,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

const enc = encodeURIComponent;

export type SourceDocument = { source: string; format: SourceFormat };
/** The model as a run executed it. */
export type RunDocument = SourceDocument & { definition: Definition; graph: Graph };

/** Only the contract's fields: the server rejects bodies with extra ones. */
const body = ({ source, format }: SourceDocument): SourceDocument => ({ source, format });

export const api = {
  listModels: (signal?: AbortSignal) => request<ModelSummary[]>("/models", { signal }),
  getModel: (id: string, signal?: AbortSignal) =>
    request<ModelDetail>(`/models/${enc(id)}`, { signal }),
  getGraph: (id: string, signal?: AbortSignal) =>
    request<Graph>(`/models/${enc(id)}/graph`, { signal }),
  createModel: (doc: SourceDocument) => send<ModelDetail>("POST", "/models", body(doc)),
  updateModel: (id: string, doc: SourceDocument) =>
    send<ModelDetail>("PUT", `/models/${enc(id)}`, body(doc)),
  deleteModel: (id: string) => request<void>(`/models/${enc(id)}`, { method: "DELETE" }),
  duplicateModel: (id: string) => send<ModelDetail>("POST", `/models/${enc(id)}/duplicate`),
  validateModel: (doc: SourceDocument, signal?: AbortSignal) =>
    send<ValidationReport>("POST", "/models/validate", body(doc), signal),
  importVensim: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<ImportedModel>("/models/import/vensim", { method: "POST", body: form });
  },
  importLatex: (text: string, name?: string) =>
    send<ImportedModel>("POST", "/models/import/latex", name ? { text, name } : { text }),
  previewData: (file: File, sheet?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (sheet) form.append("sheet", sheet);
    return request<DataPreview>("/models/data/preview", { method: "POST", body: form });
  },
  importData: (file: File, doc: SourceDocument, options: ImportOptions) => {
    const form = new FormData();
    form.append("file", file);
    form.append("body", JSON.stringify({ ...body(doc), options }));
    return request<DataImport>("/models/data/import", { method: "POST", body: form });
  },
  getTipping: (id: string, { parameter, from, to, overrides = {}, cycles = true }: TippingQuery, signal?: AbortSignal) => {
    const query = new URLSearchParams({ parameter, from: String(from), to: String(to), cycles: String(cycles) });
    if (Object.keys(overrides).length > 0) query.set("overrides", JSON.stringify(overrides));
    return request<Tipping>(`/models/${enc(id)}/tipping?${query}`, { signal });
  },
  listStories: (signal?: AbortSignal) => request<StorySummary[]>("/stories", { signal }),
  getStory: (id: string, signal?: AbortSignal) => request<Story>(`/stories/${enc(id)}`, { signal }),
  createStory: (story: StoryBody) => send<Story>("POST", "/stories", story),
  updateStory: (id: string, story: StoryBody) => send<Story>("PUT", `/stories/${enc(id)}`, story),
  deleteStory: (id: string) => request<void>(`/stories/${enc(id)}`, { method: "DELETE" }),
  /** The text with the changes of `definition`; comments and order of the original stay. */
  patchModel: (doc: SourceDocument, definition: Definition) =>
    send<SourceDocument>("POST", "/models/patch", { ...body(doc), definition }),
  runLive: (live: LiveRequest, signal?: AbortSignal) => send<SimulateResult>("POST", "/models/live", live, signal),
  listVersions: (id: string, signal?: AbortSignal) => request<Version[]>(`/models/${enc(id)}/versions`, { signal }),
  getVersion: (id: string, number: number, signal?: AbortSignal) =>
    request<VersionDetail>(`/models/${enc(id)}/versions/${number}`, { signal }),
  restoreVersion: (id: string, number: number) =>
    send<ModelDetail>("POST", `/models/${enc(id)}/versions/${number}/restore`),
  getEquations: (id: string, signal?: AbortSignal) =>
    request<{ equations: Equation[] }>(`/models/${enc(id)}/equations`, { signal }),
  getEquilibria: (id: string, overrides: Record<string, number> = {}, signal?: AbortSignal) => {
    const query = Object.keys(overrides).length > 0 ? `?overrides=${enc(JSON.stringify(overrides))}` : "";
    return request<Equilibria>(`/models/${enc(id)}/equilibria${query}`, { signal });
  },
  /** Fetched rather than linked, because a model with an untranslatable feature answers 422. */
  exportModel: async (id: string, target: ModelExport) => (await respond(`/models/${enc(id)}/export/${target}`)).blob(),
  getReadiness: (signal?: AbortSignal) => request<Readiness>("/ready", { signal }),
  getDocument: async (id: string, format: DocumentFormat) => (await respond(`/runs/${enc(id)}/report.${format}`)).blob(),
  createRun: (run: RunRequest) => send<Run>("POST", "/runs", run),
  listRuns: (options: { modelId?: string; limit?: number } = {}, signal?: AbortSignal) => {
    const query = new URLSearchParams({ limit: String(options.limit ?? 50) });
    if (options.modelId) query.set("model_id", options.modelId);
    return request<Run[]>(`/runs?${query}`, { signal });
  },
  getRun: (id: string, signal?: AbortSignal) => request<Run>(`/runs/${enc(id)}`, { signal }),
  cancelRun: (id: string) => send<Run>("POST", `/runs/${enc(id)}/cancel`),
  deleteRun: (id: string) => request<void>(`/runs/${enc(id)}`, { method: "DELETE" }),
  getResults: (id: string, signal?: AbortSignal) =>
    request<RunResult>(`/runs/${enc(id)}/results?max_points=800`, { signal }),
  getRunSource: (id: string, signal?: AbortSignal) => request<RunDocument>(`/runs/${enc(id)}/source`, { signal }),
  getLoops: (id: string, dataset: string, signal?: AbortSignal) =>
    request<Loops>(`/runs/${enc(id)}/loops?dataset=${enc(dataset)}`, { signal }),
  getCauses: (id: string, { variable, from, to, dataset = "base" }: CausesQuery, signal?: AbortSignal) => {
    const query = new URLSearchParams({ variable, from: String(from), to: String(to), dataset });
    return request<Causes>(`/runs/${enc(id)}/causes?${query}`, { signal });
  },
};

export const urls = {
  runEvents: (id: string) => `${BASE}/runs/${enc(id)}/events`,
  chart: (runId: string, chartId: string, format: "png" | "svg" | "html", theme: ThemeName) =>
    `${BASE}/runs/${enc(runId)}/charts/${enc(chartId)}.${format}?theme=${theme}`,
  report: (id: string, theme: ThemeName) => `${BASE}/runs/${enc(id)}/report.html?theme=${theme}`,
  story: (id: string, theme: ThemeName) => `${BASE}/stories/${enc(id)}/export.html?theme=${theme}`,
  export: (id: string, format: ExportFormat) => `${BASE}/runs/${enc(id)}/export.${format}`,
};

export function isActive(run: Pick<Run, "status">): boolean {
  return run.status === "queued" || run.status === "running";
}
