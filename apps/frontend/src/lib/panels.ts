import type { ChartKind, ChartSpec, Dataset, ResultBase, Series } from "./api";
import { MAX_SERIES } from "./chart-theme";
import { elementName, expandNames, matchSeries, type LabelLookup } from "./names";

export type PanelSeries = {
  /** Unique within the panel. */
  key: string;
  name: string;
  /** Categorical colour slot; follows the variable or scenario, not its position on screen. */
  slot: number;
  values: Series;
  /** Horizontal values, only for phase plots. */
  x?: Series;
};
export type Panel = {
  id: string;
  chartId: string | null;
  title: string;
  kind: ChartKind;
  unit: string;
  xLabel: string;
  series: PanelSeries[];
  /** Series left out because there are more than the palette can tell apart. */
  omitted: number;
  /** Constant values, such as thresholds, drawn as labelled horizontal lines. */
  references: { name: string; value: number }[];
};

export type PanelSpec = Omit<ChartSpec, "id"> & { id: string | null };

/** The charts of a model. If it defines none: one per stock, so that a run always shows something. */
export function chartsOf(result: Pick<ResultBase, "charts" | "variables">): PanelSpec[] {
  if (result.charts.length > 0) return result.charts;
  return result.variables
    .filter((variable) => variable.kind === "stock")
    .slice(0, 6)
    .map((variable) => ({ id: null, title: variable.label, kind: "line", x: "time", y: [variable.id] }));
}

const TIME_NAMES = new Set(["", "time"]);

export function isPhase(spec: Pick<ChartSpec, "kind" | "x">): boolean {
  return spec.kind === "phase" && !TIME_NAMES.has(spec.x);
}

/**
 * Turns a chart definition into panels. With one scenario, colour tells variables apart; with
 * several, every variable gets its own panel and colour tells the scenarios apart.
 */
export function planPanels(
  spec: PanelSpec,
  datasets: readonly Dataset[],
  visible: ReadonlySet<string>,
  labels: LabelLookup,
): Panel[] {
  const shown = datasets
    .map((dataset, slot) => ({ dataset, slot }))
    .filter(({ dataset, slot }) => visible.has(dataset.name) && slot < MAX_SERIES);
  const [first] = shown;
  if (!first) return [];
  const available = Object.keys(first.dataset.series);
  const names = expandNames(spec.y, available);
  if (names.length === 0) return [];
  const base = { chartId: spec.id, kind: spec.kind, xLabel: "" };
  const idOf = (name: string) => `${spec.id ?? "custom"}:${name}`;

  if (isPhase(spec)) {
    const candidates = matchSeries(spec.x, available);
    return names.flatMap((name) => {
      const x = candidates.find((item) => elementName(item) === elementName(name)) ?? candidates[0];
      if (!x) return [];
      return {
        ...base,
        id: idOf(name),
        title: names.length === 1 ? spec.title : `${spec.title}: ${labels(name).label}`,
        unit: axisLabel(labels, name),
        xLabel: axisLabel(labels, x),
        series: shown.map(({ dataset, slot }) => ({
          key: dataset.name,
          name: dataset.title,
          slot,
          values: dataset.series[name] ?? [],
          x: dataset.series[x] ?? [],
        })),
        omitted: 0,
        references: [],
      };
    });
  }

  if (shown.length === 1) {
    const units = new Set(names.map((name) => labels(name).unit));
    return [
      {
        ...base,
        // Charts without an id of their own are told apart by what they draw.
        id: idOf(spec.id === null ? names.join(",") : "all"),
        title: spec.title,
        unit: units.size === 1 ? [...units][0]! : "",
        series: names.slice(0, MAX_SERIES).map((name, slot) => ({
          key: name,
          name: labels(name).label,
          slot,
          values: first.dataset.series[name] ?? [],
        })),
        omitted: Math.max(0, names.length - MAX_SERIES),
        references: [],
      },
    ];
  }

  const fixed = fixedValues(names, shown.map(({ dataset }) => dataset), labels);
  const varying = names.filter((name) => !fixed.has(name));
  return varying.map((name) => ({
    ...base,
    id: idOf(name),
    // Stacking scenarios on top of each other would add up alternatives; draw lines instead.
    kind: "line",
    title: varying.length === 1 ? spec.title : labels(name).label,
    unit: labels(name).unit,
    series: shown.map(({ dataset, slot }) => ({
      key: dataset.name,
      name: dataset.title,
      slot,
      values: dataset.series[name] ?? [],
    })),
    omitted: 0,
    references: [...fixed]
      .filter(([other]) => labels(other).unit === labels(name).unit)
      .map(([other, value]) => ({ name: labels(other).label, value })),
  }));
}

/**
 * Variables with one constant value in every scenario, if another variable with the same unit is
 * drawn that they can be compared with. The engine applies the same rule to its charts.
 */
function fixedValues(names: readonly string[], datasets: readonly Dataset[], labels: LabelLookup): Map<string, number> {
  const fixed = new Map<string, number>();
  for (const name of names) {
    const value = datasets[0]?.series[name]?.[0];
    if (typeof value !== "number") continue;
    if (datasets.every(({ series }) => series[name]?.every((item) => item === value))) fixed.set(name, value);
  }
  const units = new Set(names.filter((name) => !fixed.has(name)).map((name) => labels(name).unit));
  return new Map([...fixed].filter(([name]) => units.has(labels(name).unit)));
}

function axisLabel(labels: LabelLookup, name: string): string {
  const { label, unit } = labels(name);
  return unit ? `${label} (${unit})` : label;
}

/** Splits picked variables so that one axis never carries two units. */
export function groupByUnit(names: readonly string[], labels: LabelLookup): { unit: string; names: string[] }[] {
  const groups = new Map<string, string[]>();
  for (const name of names) {
    const { unit } = labels(name);
    groups.set(unit, [...(groups.get(unit) ?? []), name]);
  }
  return [...groups].map(([unit, members]) => ({ unit, names: members }));
}
