import type {
  CalibrationSpec,
  DiscoverySpec,
  Distribution,
  ForecastSpec,
  InformationSpec,
  OptimizationSpec,
  PolicySpec,
  Reduction,
  SensitivitySpec,
} from "./api";
import type { Constant, Scenario } from "./definition";

export type DistributionName = Distribution["distribution"];

/** Fields of each distribution, in the order in which the form shows them. */
export const DISTRIBUTION_FIELDS: Record<DistributionName, readonly { key: string; label: string }[]> = {
  uniform: [
    { key: "min", label: "Min" },
    { key: "max", label: "Max" },
  ],
  normal: [
    { key: "mean", label: "Mean" },
    { key: "sd", label: "Std. deviation" },
  ],
  lognormal: [
    { key: "mean", label: "Mean of log" },
    { key: "sd", label: "Std. dev. of log" },
  ],
  triangular: [
    { key: "min", label: "Min" },
    { key: "mode", label: "Mode" },
    { key: "max", label: "Max" },
  ],
};

export type ParameterRow = {
  constant: string;
  distribution: DistributionName;
  values: Record<string, number | undefined>;
};

const tidy = (value: number) => Number(value.toPrecision(4));

/** Starting values for a distribution, centred on the constant's current value. */
export function defaultRow(constant: Constant, distribution: DistributionName = "uniform"): ParameterRow {
  const { id, value, min, max } = constant;
  const spread = tidy(Math.abs(value) * 0.1 || (max - min) * 0.1);
  const values: Record<DistributionName, ParameterRow["values"]> = {
    uniform: { min, max },
    normal: { mean: value, sd: spread },
    lognormal: { mean: tidy(value > 0 ? Math.log(value) : 0), sd: 0.1 },
    triangular: { min, mode: value, max },
  };
  return { constant: id, distribution, values: values[distribution] };
}

type Built<T> = { spec: T; problem: null } | { spec: null; problem: string };
const fail = (problem: string) => ({ spec: null, problem }) as const;

function checkRow(row: ParameterRow): string | null {
  const fields = DISTRIBUTION_FIELDS[row.distribution];
  const missing = fields.find((field) => row.values[field.key] === undefined);
  if (missing) return `${row.constant}: enter a value for ${missing.label.toLowerCase()}.`;
  const { min, max, mode, sd } = row.values;
  if (min !== undefined && max !== undefined && min >= max) return `${row.constant}: min must be below max.`;
  if (mode !== undefined && (mode < min! || mode > max!)) return `${row.constant}: mode must lie between min and max.`;
  if (sd !== undefined && sd <= 0) return `${row.constant}: the deviation must be above zero.`;
  return null;
}

const toDistribution = (row: ParameterRow) => ({ distribution: row.distribution, ...row.values }) as Distribution;
const toDistributions = (rows: readonly ParameterRow[]) =>
  Object.fromEntries(rows.map((row) => [row.constant, toDistribution(row)]));

export function buildSensitivity(input: {
  method: NonNullable<SensitivitySpec["method"]>;
  rows: readonly ParameterRow[];
  outputs: readonly string[];
  runs: number | undefined;
  sampling: SensitivitySpec["sampling"];
  seed: number | undefined;
}): Built<SensitivitySpec> {
  if (input.rows.length === 0) return fail("Add at least one constant to vary.");
  if (input.outputs.length === 0) return fail("Choose at least one variable to observe.");
  if (!input.runs || input.runs < 2 || !Number.isInteger(input.runs)) return fail("Runs must be a whole number of 2 or more.");
  const problem = input.rows.map(checkRow).find((item) => item !== null);
  if (problem) return fail(problem);
  return {
    spec: {
      ...(input.method === "sobol" ? { method: input.method } : {}),
      runs: input.runs,
      sampling: input.sampling,
      ...(input.seed === undefined ? {} : { seed: input.seed }),
      parameters: toDistributions(input.rows),
      outputs: [...input.outputs],
    },
    problem: null,
  };
}

export type RangeRow = { constant: string; min: number | undefined; max: number | undefined };

function checkRanges(rows: readonly RangeRow[]): string | null {
  if (rows.length === 0) return "Add at least one constant to adjust.";
  for (const row of rows) {
    if (row.min === undefined || row.max === undefined) return `${row.constant}: enter both limits.`;
    if (row.min >= row.max) return `${row.constant}: min must be below max.`;
  }
  return null;
}
const toRanges = (rows: readonly RangeRow[]) =>
  Object.fromEntries(rows.map((row) => [row.constant, [row.min!, row.max!] as [number, number]]));

export function buildOptimization(input: {
  goal: OptimizationSpec["goal"];
  variable: string;
  reduce: NonNullable<OptimizationSpec["reduce"]>;
  data: string;
  rows: readonly RangeRow[];
  maxEvaluations: number | undefined;
}): Built<OptimizationSpec> {
  if (!input.variable) return fail("Choose the variable to optimize.");
  if (input.goal === "fit" && !input.data) return fail("Choose the data series to fit.");
  const problem = checkRanges(input.rows);
  if (problem) return fail(problem);
  if (!input.maxEvaluations || input.maxEvaluations < 1) return fail("Evaluations must be 1 or more.");
  return {
    spec: {
      goal: input.goal,
      variable: input.variable,
      ...(input.goal === "fit" ? { data: input.data } : { reduce: input.reduce }),
      parameters: toRanges(input.rows),
      max_evaluations: input.maxEvaluations,
    },
    problem: null,
  };
}

export type ObservationRow = { variable: string; data: string; error: "normal" | "lognormal" };

export function buildCalibration(input: {
  observations: readonly ObservationRow[];
  rows: readonly ParameterRow[];
  samples: number | undefined;
  seed: number | undefined;
}): Built<CalibrationSpec> {
  if (input.observations.length === 0) return fail("Add at least one series of measurements.");
  const open = input.observations.find((row) => !row.variable || !row.data);
  if (open) return fail("Choose a variable and its measurements.");
  if (input.rows.length === 0) return fail("Add at least one constant to estimate.");
  const problem = input.rows.map(checkRow).find((item) => item !== null);
  if (problem) return fail(problem);
  if (!input.samples || input.samples < 200 || input.samples > 50_000 || !Number.isInteger(input.samples)) {
    return fail("Samples must be a whole number from 200 to 50,000.");
  }
  return {
    spec: {
      observations: input.observations.map((row) => ({ ...row })),
      parameters: toDistributions(input.rows),
      samples: input.samples,
      ...(input.seed === undefined ? {} : { seed: input.seed }),
    },
    problem: null,
  };
}

export type ObjectiveRow = { variable: string; goal: "maximize" | "minimize"; reduce: Reduction };
export type ConstraintRow = { variable: string; reduce: Reduction; min: number | undefined; max: number | undefined };

export function buildPolicy(input: {
  objectives: readonly ObjectiveRow[];
  constraints: readonly ConstraintRow[];
  rows: readonly RangeRow[];
  uncertain: readonly ParameterRow[];
  measure: NonNullable<PolicySpec["measure"]>;
  futures: number | undefined;
  population: number | undefined;
  generations: number | undefined;
}): Built<PolicySpec> {
  if (input.objectives.length === 0) return fail("Add at least one goal.");
  if (input.objectives.some((row) => !row.variable)) return fail("Choose a variable for each goal.");
  for (const row of input.constraints) {
    if (!row.variable) return fail("Choose a variable for each limit.");
    if (row.min === undefined && row.max === undefined) return fail(`${row.variable}: enter a lowest or highest value.`);
    if (row.min !== undefined && row.max !== undefined && row.min > row.max) {
      return fail(`${row.variable}: the lowest value must not exceed the highest.`);
    }
  }
  const problem = checkRanges(input.rows) ?? input.uncertain.map(checkRow).find((item) => item !== null);
  if (problem) return fail(problem);
  const shared = input.uncertain.find((row) => input.rows.some((other) => other.constant === row.constant));
  if (shared) return fail(`${shared.constant} cannot be both a decision and uncertain.`);
  const within = (value: number | undefined, low: number, high: number) =>
    value !== undefined && Number.isInteger(value) && value >= low && value <= high;
  if (!within(input.population, 8, 400)) return fail("Policies per round must be a whole number from 8 to 400.");
  if (!within(input.generations, 1, 500)) return fail("Rounds must be a whole number from 1 to 500.");
  if (input.uncertain.length > 0 && !within(input.futures, 2, 1000)) {
    return fail("Futures must be a whole number from 2 to 1,000.");
  }
  return {
    spec: {
      objectives: input.objectives.map((row) => ({ ...row })),
      ...(input.constraints.length === 0
        ? {}
        : {
            constraints: input.constraints.map(({ variable, reduce, min, max }) => ({
              variable,
              reduce,
              ...(min === undefined ? {} : { min }),
              ...(max === undefined ? {} : { max }),
            })),
          }),
      parameters: toRanges(input.rows),
      ...(input.uncertain.length === 0
        ? {}
        : { uncertain: toDistributions(input.uncertain), futures: input.futures, measure: input.measure }),
      population: input.population,
      generations: input.generations,
    },
    problem: null,
  };
}

const wholeWithin = (value: number | undefined, low: number, high: number): value is number =>
  value !== undefined && Number.isInteger(value) && value >= low && value <= high;

export function buildForecast(input: {
  calibration: string;
  cutoffs: readonly (number | undefined)[];
  horizon: number | undefined;
  /** Start and end of the run. */
  time: { start: number; stop: number };
}): Built<ForecastSpec> {
  const { start, stop } = input.time;
  if (!input.calibration) return fail("Choose the calibration to check.");
  const cutoffs = input.cutoffs.filter((value) => value !== undefined);
  if (cutoffs.length === 0) return fail("Enter at least one time up to which the data are used.");
  const outside = cutoffs.find((value) => value <= start || value >= stop);
  if (outside !== undefined) return fail(`${outside} is not between the start (${start}) and the end (${stop}) of the run.`);
  if (new Set(cutoffs).size < cutoffs.length) return fail("Each time can be used only once.");
  if (input.horizon !== undefined && input.horizon <= 0) return fail("The length of the forecast must be above zero.");
  return {
    spec: {
      calibration: input.calibration,
      cutoffs: cutoffs.sort((a, b) => a - b),
      ...(input.horizon === undefined ? {} : { horizon: input.horizon }),
    },
    problem: null,
  };
}

export function buildDiscovery(input: {
  outcome: ConstraintRow;
  rows: readonly ParameterRow[];
  runs: number | undefined;
  seed: number | undefined;
}): Built<DiscoverySpec> {
  const { variable, reduce, min, max } = input.outcome;
  if (!variable) return fail("Choose the variable that tells the outcome.");
  if (min === undefined && max === undefined) return fail("Enter above or below which value the outcome is of interest.");
  if (min !== undefined && max !== undefined && min > max) return fail("The lower limit of the outcome must not exceed the upper one.");
  if (input.rows.length === 0) return fail("Add at least one uncertain constant.");
  const problem = input.rows.map(checkRow).find((item) => item !== null);
  if (problem) return fail(problem);
  if (!wholeWithin(input.runs, 50, 20_000)) return fail("Runs must be a whole number from 50 to 20,000.");
  return {
    spec: {
      outcome: { variable, reduce, ...(min === undefined ? {} : { min }), ...(max === undefined ? {} : { max }) },
      parameters: toDistributions(input.rows),
      runs: input.runs,
      ...(input.seed === undefined ? {} : { seed: input.seed }),
    },
    problem: null,
  };
}

export function buildInformation(input: {
  options: readonly string[];
  objective: ObjectiveRow;
  rows: readonly ParameterRow[];
  runs: number | undefined;
  seed: number | undefined;
  scenarios: readonly Scenario[];
}): Built<InformationSpec> {
  if (input.options.length < 2) return fail("Choose at least two scenarios to decide between.");
  if (input.options.length > 10) return fail("Choose at most ten scenarios.");
  if (!input.objective.variable) return fail("Choose the variable that tells how good an option is.");
  if (input.rows.length === 0) return fail("Add at least one uncertain constant.");
  const problem = input.rows.map(checkRow).find((item) => item !== null);
  if (problem) return fail(problem);
  for (const name of input.options) {
    const scenario = input.scenarios.find((item) => item.name === name);
    const fixed = input.rows.find((row) => scenario && row.constant in scenario.overrides);
    if (fixed) return fail(`${scenario!.title} sets ${fixed.constant} itself, so it cannot also be uncertain.`);
  }
  if (!wholeWithin(input.runs, 100, 20_000)) return fail("Futures must be a whole number from 100 to 20,000.");
  return {
    spec: {
      options: [...input.options],
      objective: { ...input.objective },
      uncertain: toDistributions(input.rows),
      runs: input.runs,
      ...(input.seed === undefined ? {} : { seed: input.seed }),
    },
    problem: null,
  };
}
