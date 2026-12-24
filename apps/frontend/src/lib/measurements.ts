import type { DataPreview, Definition, ImportOptions, ImportSeries, SourceFormat } from "./api";
import { calendarUnit, parseDate } from "./dates";
import { readDataNames, readTime } from "./definition";
import { nameProblem, toName } from "./expression";
import { takenNames } from "./structure";

/** One data series to create, as the form shows it. */
export type SeriesRow = {
  column: string;
  /** Text in the split column that picks the rows of this series; null when the table is wide. */
  part: string | null;
  included: boolean;
  name: string;
  label: string;
  unit: string;
  factor: number | undefined;
  mode: NonNullable<ImportSeries["mode"]>;
};

export type ImportForm = {
  time: string;
  split: string;
  rows: SeriesRow[];
  /** Date at time 0; empty for the first date of the data. */
  origin: string;
  /** Unit of time; empty for the one that fits the spacing of the data. */
  unit: string;
  missing: NonNullable<ImportOptions["missing"]>;
  duplicates: NonNullable<ImportOptions["duplicates"]>;
};

const lower = (text: string) => toName(text).toLowerCase() || "series";

/** A name that neither the model nor another row uses: `cases`, `cases_2`, ... */
export function freshName(wanted: string, taken: ReadonlySet<string>): string {
  const base = nameProblem(lower(wanted), new Set()) === null ? lower(wanted) : `observed_${lower(wanted).replace(/^_+/, "")}`;
  let name = base;
  for (let count = 2; nameProblem(name, taken) !== null; count += 1) name = `${base}_${count}`;
  return name;
}

/** "Cases (person/day)" names a column and its unit. */
export function readHeading(column: string): { label: string; unit: string } {
  const match = /^(.*?)\s*[([]([^()[\]]+)[)\]]\s*$/.exec(column);
  return match?.[1] ? { label: match[1].trim(), unit: match[2]!.trim() } : { label: column.trim(), unit: "" };
}

/** Rows for every wanted column, once for each text of the split column when there is one. */
export function seriesRows(preview: DataPreview, columns: readonly string[], split: string, definition: Definition): SeriesRow[] {
  const taken = takenNames(definition);
  const parts = preview.columns.find((column) => column.name === split)?.values ?? null;
  return columns.flatMap((column) =>
    (parts ?? [null]).map((part) => {
      const { label, unit } = readHeading(column);
      const shown = part === null ? label : `${label}, ${part}`;
      const name = freshName(shown, taken);
      taken.add(name);
      return { column, part, included: true, name, label: shown, unit, factor: 1, mode: "linear" as const };
    }),
  );
}

/** Columns that can be the split of a long table: texts that repeat. */
export const splitColumns = (preview: DataPreview) => preview.columns.filter((column) => column.kind === "text" && (column.values?.length ?? 0) > 1);

export function startForm(preview: DataPreview, definition: Definition): ImportForm {
  const time = preview.suggestion.time ?? preview.columns.find((column) => column.kind !== "text")?.name ?? "";
  const wanted = preview.suggestion.series.filter((column) => column !== time);
  const model = readTime(definition);
  const dated = preview.columns.find((column) => column.name === time)?.kind === "date";
  return {
    time,
    split: "",
    rows: seriesRows(preview, wanted, "", definition),
    origin: dated && model.origin === null ? firstDate(preview, time) : "",
    unit: "",
    missing: "skip",
    duplicates: "error",
  };
}

/** The first date of a column if it is written as an ISO date; other forms are read by the server. */
function firstDate(preview: DataPreview, column: string): string {
  const index = preview.columns.findIndex((item) => item.name === column);
  const text = preview.preview[0]?.[index] ?? preview.columns[index]?.examples[0] ?? "";
  return parseDate(text) === null ? "" : text.slice(0, 10);
}

/** Which settings of the calendar the file needs and the model lacks. */
export function calendarNeeds(preview: DataPreview, time: string, definition: Definition): { dated: boolean; origin: boolean; unit: boolean; misfit: string | null } {
  const model = readTime(definition);
  const dated = preview.columns.find((column) => column.name === time)?.kind === "date";
  return {
    dated,
    origin: dated && model.origin === null,
    unit: dated && model.unit === "",
    misfit: dated && model.unit !== "" && calendarUnit(model.unit) === null ? model.unit : null,
  };
}

export function buildImport(
  form: ImportForm,
  preview: DataPreview,
  definition: Definition,
): { options: ImportOptions; problem: null } | { options: null; problem: string } {
  const fail = (problem: string) => ({ options: null, problem }) as const;
  if (!form.time) return fail("Choose the column with the time.");
  const needs = calendarNeeds(preview, form.time, definition);
  if (needs.misfit) return fail(`The model counts time in “${needs.misfit}”, which is no unit of the calendar, so dates cannot be placed. Change the unit first.`);
  if (needs.origin && form.origin && parseDate(form.origin) === null) return fail("Write the date at time 0 like 2020-03-01.");
  const rows = form.rows.filter((row) => row.included && row.column !== form.time);
  if (rows.length === 0) return fail("Choose at least one column to import.");
  // A series that is there already may be replaced; any other variable may not.
  const existing = new Set(readDataNames(definition));
  const taken = new Set([...takenNames(definition)].filter((name) => !existing.has(name)));
  for (const row of rows) {
    const problem = nameProblem(row.name, taken);
    if (problem) return fail(`${row.label || row.column}: ${problem}`);
    taken.add(row.name);
    if (row.factor === undefined || row.factor === 0) return fail(`${row.name}: enter a factor other than zero.`);
  }
  return {
    options: {
      ...(preview.sheet === null ? {} : { sheet: preview.sheet }),
      time: form.time,
      ...(needs.origin && form.origin ? { origin: form.origin } : {}),
      ...(needs.unit && form.unit ? { unit: form.unit } : {}),
      series: rows.map((row) => ({
        column: row.column,
        name: row.name,
        ...(row.label.trim() ? { label: row.label.trim() } : {}),
        ...(row.unit.trim() ? { unit: row.unit.trim() } : {}),
        ...(row.factor === 1 ? {} : { factor: row.factor }),
        mode: row.mode,
        ...(row.part === null ? {} : { split_value: row.part }),
      })),
      ...(form.split ? { split: form.split } : {}),
      missing: form.missing,
      duplicates: form.duplicates,
    },
    problem: null,
  };
}

/** Numbers and quoted texts of a list that starts at `from`: `[1, 2]`, or lines that begin with a dash. */
function readList(text: string, from: number): string[] {
  const rest = text.slice(from);
  const clean = (item: string) => item.replace(/\s#.*$/, "").trim().replace(/^["']|["']$/g, "");
  const flow = /^\s*\[([^\]]*)\]/.exec(rest);
  if (flow) return flow[1]!.split(",").map(clean).filter(Boolean);
  const items: string[] = [];
  for (const line of rest.split("\n").slice(1)) {
    const item = /^\s*-\s+(.+)$/.exec(line);
    if (!item) break;
    items.push(clean(item[1]!));
  }
  return items;
}

/**
 * Points of a data series, read from the text of a model that is not saved yet; `[]` when the text
 * is written in a way that this does not know. The server returns only the text, and a parser for
 * three formats would be a lot of code for a preview.
 */
export function readPoints(source: string, format: SourceFormat, name: string): { time: string; value: number }[] {
  let times: unknown;
  let values: unknown;
  if (format === "json") {
    try {
      ({ times, values } = (JSON.parse(source) as { data: Record<string, { times: unknown; values: unknown }> }).data[name]!);
    } catch {
      return [];
    }
  } else {
    const text = source.replaceAll("\r\n", "\n");
    const escaped = name.replace(/\W/g, "");
    const section = format === "toml" ? /^\s*\[data[.\]]/m.exec(text) : /^data\s*:/m.exec(text);
    if (!section) return [];
    const inside = text.slice(section.index);
    const start = (format === "toml" ? new RegExp(`^(?:\\[data\\."?${escaped}"?\\]|"?${escaped}"?\\s*=\\s*\\{)`, "m") : new RegExp(`^\\s+["']?${escaped}["']?\\s*:|[{,]\\s*${escaped}\\s*:`, "m")).exec(inside);
    if (!start) return [];
    const body = inside.slice(start.index + start[0].length);
    const list = (key: string) => {
      const found = new RegExp(`["']?\\b${key}["']?\\s*[:=]`).exec(body);
      return found ? readList(body, found.index + found[0].length) : [];
    };
    [times, values] = [list("times"), list("values")];
  }
  if (!Array.isArray(times) || !Array.isArray(values) || times.length !== values.length) return [];
  const points = times.map((time, index) => ({ time: String(time), value: Number((values as unknown[])[index]) }));
  return points.every((point) => Number.isFinite(point.value)) ? points : [];
}
