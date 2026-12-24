import type {
  CalibrationSpec,
  Definition,
  DiscoverySpec,
  ForecastSpec,
  InformationSpec,
  OptimizationSpec,
  PolicySpec,
  SensitivitySpec,
} from "./api";
import { calendarFrom, parseDate } from "./dates";
import { humanize } from "./names";

export type Constant = {
  id: string;
  label: string;
  value: number;
  unit: string;
  doc: string;
  min: number;
  max: number;
  step: number;
};
export type Scenario = { name: string; title: string; overrides: Record<string, number> };
export type TimeSettings = {
  start: number;
  stop: number;
  step: number;
  saveStep: number | null;
  unit: string;
  method: string;
  /** ISO date at time 0, for models with a calendar. */
  origin: string | null;
};

function record(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
const text = (value: unknown): string => (typeof value === "string" ? value : "");
const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

/** Slider bounds for a constant without a declared range: zero to twice its value. */
export function defaultRange(value: number): [number, number, number] {
  if (value === 0) return [0, 1, 0.01];
  const span = niceCeil(Math.abs(value) * 2);
  const step = 10 ** Math.floor(Math.log10(span / 100));
  return value > 0 ? [0, span, step] : [-span, 0, step];
}

/** Next 1, 2 or 5 times a power of ten. */
export function niceCeil(value: number): number {
  const power = 10 ** Math.floor(Math.log10(value));
  const lead = value / power;
  const nice = lead <= 1 ? 1 : lead <= 2 ? 2 : lead <= 5 ? 5 : 10;
  return Number((nice * power).toPrecision(3));
}

function readRange(range: unknown, value: number): [number, number, number] {
  if (!Array.isArray(range) || !isNumber(range[0]) || !isNumber(range[1]) || range[1] <= range[0]) {
    return defaultRange(value);
  }
  const [min, max, step] = range as [number, number, unknown];
  return [min, max, isNumber(step) && step > 0 ? step : Number(((max - min) / 100).toPrecision(2))];
}

type Element = { suffix: string; value: unknown };

/** Elements of an array constant whose value is a scalar, a (nested) list or a (nested) mapping. */
function readElements(value: unknown, dims: readonly string[], dimensions: Record<string, unknown>): Element[] {
  const [dim, ...rest] = dims;
  if (dim === undefined) return [{ suffix: "", value }];
  const names = dimensions[dim];
  if (!Array.isArray(names)) return [];
  return names.flatMap((name: unknown, index) => {
    const inner = isNumber(value) ? value : Array.isArray(value) ? value[index] : record(value)[String(name)];
    return readElements(inner, rest, dimensions).map((element) => ({
      suffix: element.suffix ? `${String(name)},${element.suffix}` : String(name),
      value: element.value,
    }));
  });
}

/** Constants that a run can override; every element of an array constant counts as one. */
export function readConstants(definition: Definition): Constant[] {
  const dimensions = record(definition.dimensions);
  return Object.entries(record(definition.constants)).flatMap(([id, raw]) => {
    const body = isNumber(raw) ? { value: raw } : record(raw);
    const dims = Array.isArray(body.dims) ? body.dims.map(String) : [];
    const label = text(body.label) || humanize(id);
    return readElements(body.value, dims, dimensions).flatMap(({ suffix, value }) => {
      if (!isNumber(value)) return [];
      const [min, max, step] = readRange(body.range, value);
      return {
        id: suffix ? `${id}[${suffix}]` : id,
        label: suffix ? `${label} [${suffix}]` : label,
        value,
        unit: text(body.unit),
        doc: text(body.doc),
        min: Math.min(min, value),
        max: Math.max(max, value),
        step,
      };
    });
  });
}

export function readScenarios(definition: Definition): Scenario[] {
  const declared = Object.entries(record(definition.scenarios)).map(([name, raw]) => {
    const body = record(raw);
    const overrides = Object.entries(record(body.set)).filter((entry): entry is [string, number] => isNumber(entry[1]));
    return { name, title: text(body.title) || humanize(name), overrides: Object.fromEntries(overrides) };
  });
  if (declared.some((scenario) => scenario.name === "base")) return declared;
  return [{ name: "base", title: "Base", overrides: {} }, ...declared];
}

export function readTime(definition: Definition): TimeSettings {
  const time = record(definition.time);
  return {
    start: isNumber(time.start) ? time.start : 0,
    stop: isNumber(time.stop) ? time.stop : 100,
    step: isNumber(time.step) ? time.step : 1,
    saveStep: isNumber(time.save_step) ? time.save_step : null,
    unit: text(time.unit),
    method: text(time.method) || "euler",
    origin: text(time.origin) || null,
  };
}

type AnySpec =
  | SensitivitySpec
  | OptimizationSpec
  | CalibrationSpec
  | PolicySpec
  | ForecastSpec
  | DiscoverySpec
  | InformationSpec;

export function readNamedSpecs<T extends AnySpec>(
  definition: Definition,
  section: "sensitivity" | "optimization" | "calibration" | "policies" | "forecasts" | "discovery" | "information",
): { name: string; spec: Partial<T> }[] {
  return Object.entries(record(definition[section])).map(([name, spec]) => ({
    name,
    spec: record(spec) as Partial<T>,
  }));
}

export type ModelTest = {
  name: string;
  title: string;
  check: string;
  overrides: Record<string, number>;
  scenario: string | null;
};

/** Statements that must hold in every run, as written in the model. */
export function readTests(definition: Definition): ModelTest[] {
  return Object.entries(record(definition.tests)).map(([name, raw]) => {
    const body = typeof raw === "string" ? { check: raw } : record(raw);
    const overrides = Object.entries(record(body.set)).filter((entry): entry is [string, number] => isNumber(entry[1]));
    return {
      name,
      title: text(body.title) || humanize(name),
      check: text(body.check),
      overrides: Object.fromEntries(overrides),
      scenario: text(body.scenario) || null,
    };
  });
}

/** Times of the measurements of a data series as model times, also when the file gives dates. */
export function readDataTimes(definition: Definition, name: string): number[] {
  const { times } = record(record(definition.data)[name]);
  if (!Array.isArray(times)) return [];
  const calendar = calendarFrom(readTime(definition));
  return times.flatMap((item: unknown) => {
    if (isNumber(item)) return item;
    const stamp = parseDate(text(item));
    return stamp === null || !calendar ? [] : calendar.timeAt(stamp);
  });
}

/** Moments after half and after three quarters of the measurements, to check forecasts from. */
export function defaultCutoffs(definition: Definition, series: readonly string[]): number[] {
  const { start, stop } = readTime(definition);
  const times = [...new Set(series.flatMap((name) => readDataTimes(definition, name)))].sort((a, b) => a - b);
  const inside = times.filter((time) => time > start && time < stop);
  // The last measurement has none after it that could tell whether the forecast was right.
  const usable = inside.filter((time) => time < times.at(-1)!);
  if (usable.length === 0) return [Number((start + (stop - start) / 2).toPrecision(6))];
  const at = (share: number) => usable[Math.min(usable.length - 1, Math.floor(usable.length * share))]!;
  return [...new Set([at(0.5), at(0.75)])];
}

export function readDataNames(definition: Definition): string[] {
  return Object.keys(record(definition.data));
}
