import type { Dataset, Run, RunResult, Series } from "./api";
import type { Calendar } from "./dates";
import { createLabelLookup } from "./names";

export const MAX_COMPARED = 4;

/** One run in a comparison; its colour slot is its place in the list. */
export type Compared = {
  runId: string;
  name: string;
  slot: number;
  timeUnit: string;
  times: readonly number[];
  calendar: Calendar | null;
  dataset: Dataset;
  labels: ReturnType<typeof createLabelLookup>;
};

/** Runs that have complete time series once they are finished. */
const WITH_CURVES = new Set<Run["kind"]>(["simulate", "optimize", "calibrate", "policy"]);
export const comparable = (run: Pick<Run, "kind" | "status">) => run.status === "succeeded" && WITH_CURVES.has(run.kind);

/** The calendar that all runs share, or whether there are several: equal numbers are then not equal dates. */
export function sharedCalendar(runs: readonly Pick<Compared, "times" | "calendar">[]): { calendar: Calendar | null; differ: boolean } {
  const [first] = runs;
  if (!first || runs.every((run) => run.calendar === null)) return { calendar: null, differ: false };
  const same = runs.every(({ times, calendar }) => {
    if (!calendar || !first.calendar) return false;
    return [times[0]!, times.at(-1)!].every((time) => {
      const inside = time >= first.times[0]! && time <= first.times.at(-1)!;
      // Outside the first run its calendar is only an estimate, and months have different lengths.
      return Math.abs(calendar.stampAt(time) - first.calendar!.stampAt(time)) < (inside ? 60_000 : 5 * 86_400_000);
    });
  });
  if (!same) return { calendar: null, differ: true };
  // The run that goes on longest knows the most dates.
  return { calendar: runs.reduce((best, run) => (run.times.at(-1)! > best.times.at(-1)! ? run : best)).calendar, differ: false };
}

/** "B: Careful predators"; the model is part of the name only when it tells the runs apart. */
export function comparedNames(runs: readonly { model: string; title: string; slot: number }[]): string[] {
  const several = new Set(runs.map((run) => run.model)).size > 1;
  return runs.map(({ model, title, slot }) => `${LETTERS[slot]}: ${several ? `${model}, ` : ""}${title}`);
}
export const LETTERS = ["A", "B", "C", "D"];

/** Complete time series of a run; sensitivity analyses and tests have none. */
export function datasetsOf(result: RunResult): Dataset[] {
  return "datasets" in result ? result.datasets : [];
}

/** The dataset asked for, else the last: a custom or optimised one is listed after its baseline. */
export function pickDataset(result: RunResult, wanted: string | undefined): Dataset | undefined {
  const datasets = datasetsOf(result);
  return datasets.find((item) => item.name === wanted) ?? datasets.at(-1);
}

/** Variables that all runs have with the same unit, and those left out because units differ. */
export function sharedVariables(runs: readonly Compared[]): { shared: string[]; conflicting: string[] } {
  const [first, ...others] = runs;
  if (!first) return { shared: [], conflicting: [] };
  const common = Object.keys(first.dataset.series).filter((id) => others.every((run) => id in run.dataset.series));
  const agrees = (id: string) => {
    const units = new Set(runs.map((run) => run.labels(id).unit).filter(Boolean));
    return units.size <= 1;
  };
  return { shared: common.filter(agrees), conflicting: common.filter((id) => !agrees(id)) };
}

export type FinalRow = { id: string; finals: (number | null)[]; changes: (number | null)[]; shares: (number | null)[] };

const lastOf = (values: Series | undefined) => values?.at(-1) ?? null;

/** Final values, and their differences from the first run. */
export function finalRows(runs: readonly Compared[], ids: readonly string[]): FinalRow[] {
  return ids.map((id) => {
    const finals = runs.map((run) => lastOf(run.dataset.series[id]));
    const [base] = finals;
    const changes = finals.map((value) => (value === null || base === null || base === undefined ? null : value - base));
    const shares = changes.map((change) => (change === null || !base ? null : change / Math.abs(base)));
    return { id, finals, changes, shares };
  });
}

export type Comparison = { runs: { id: string; dataset?: string }[]; variables: string[] };

/** `?runs=a,b:custom&vars=prey;predators`; `;` because names of array elements contain commas. */
export function readComparison(query: URLSearchParams): Comparison {
  const runs = (query.get("runs") ?? "")
    .split(",")
    .filter(Boolean)
    .slice(0, MAX_COMPARED)
    .map((entry) => {
      const [id = "", dataset] = entry.split(":");
      return dataset ? { id, dataset } : { id };
    });
  const unique = runs.filter((run, index) => runs.findIndex((other) => other.id === run.id && other.dataset === run.dataset) === index);
  return { runs: unique, variables: (query.get("vars") ?? "").split(";").filter(Boolean) };
}

export function writeComparison({ runs, variables }: Comparison): string {
  const query = new URLSearchParams();
  if (runs.length > 0) query.set("runs", runs.map(({ id, dataset }) => (dataset ? `${id}:${dataset}` : id)).join(","));
  if (variables.length > 0) query.set("vars", variables.join(";"));
  // Commas and colons are legal in a query; keep the address readable.
  return query.toString().replaceAll("%2C", ",").replaceAll("%3A", ":").replaceAll("%3B", ";");
}
