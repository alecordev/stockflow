import type {
  Block,
  Dataset,
  Decisions,
  Definition,
  LiveRequest,
  Run,
  RunResult,
  SimulateResult,
  SourceDocument,
  Story,
  StoryBody,
  TimeOverrides,
} from "./api";
import { formatNumber } from "./format";
import { defaultDecisions } from "./game";
import { expandNames, type LabelLookup } from "./names";
import { chartsOf, groupByUnit, type Panel, type PanelSpec } from "./panels";

/** Stories: texts and live results in an order that a person chose. */

export type BlockKind = Block["kind"];
export type RunBlock = Exclude<Block, { kind: "text" }>;

export const MAX_BLOCKS = 100;
export const BLOCK_NAMES: Record<BlockKind, string> = {
  text: "Text",
  chart: "Chart",
  numbers: "Numbers",
  sliders: "Sliders",
  map: "Map",
  diagram: "Diagram",
};

/** Blocks need complete time series of scenarios, so only simulations can be shown. */
export const canTell = (run: Pick<Run, "kind" | "status">) => run.kind === "simulate" && run.status === "succeeded";

export function findRuns(runs: readonly Run[], text: string): Run[] {
  const words = text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return runs.filter((run) => {
    const name = `${run.model_title} ${run.name.replaceAll("_", " ")}`.toLowerCase();
    return canTell(run) && words.every((word) => name.includes(word));
  });
}

/** An empty block. Without a run it cannot be saved yet. */
export function newBlock(kind: BlockKind, runId = ""): Block {
  const base = { run_id: runId, caption: "" };
  switch (kind) {
    case "text":
      return { kind, markdown: "" };
    case "chart":
      return { kind, ...base, chart: null, variables: [], datasets: [] };
    case "numbers":
      return { kind, ...base, variables: [], dataset: "" };
    case "sliders":
      return { kind, ...base, constants: [], variables: [] };
    case "map":
      return { kind, ...base, map: "", dataset: "" };
    case "diagram":
      return { kind, ...base };
  }
}

const stocksOf = (result: SimulateResult, count: number) => {
  const available = Object.keys(result.datasets[0]?.series ?? {});
  return expandNames(result.variables.filter((variable) => variable.kind === "stock").map((variable) => variable.id), available).slice(0, count);
};

/** Constants of a run that a slider can move: those without dimensions. The `variables` of a result do not list constants. */
export const slidable = (result: SimulateResult): string[] => Object.keys(result.datasets[0]?.parameters ?? {}).filter((id) => !id.includes("["));

/** Keeps what a block shows if the run has it, and fills the rest with a sensible start. */
export function fitBlock(block: Block, result: RunResult, definition: Definition = {}): Block {
  if (block.kind === "text" || block.kind === "diagram" || result.kind !== "simulate") return block;
  const series = Object.keys(result.datasets[0]?.series ?? {});
  const present = (ids: readonly string[]) => ids.filter((id) => expandNames([id], series).length > 0);
  // The scenario that a person changed last stands at the end, as on the page of the run.
  const names = result.datasets.map((item) => item.name);
  const dataset = "dataset" in block && names.includes(block.dataset) ? block.dataset : (names.at(-1) ?? "base");
  switch (block.kind) {
    case "chart": {
      const variables = present(block.variables);
      const chart = result.charts.some((item) => item.id === block.chart) ? block.chart : variables.length > 0 ? null : (result.charts[0]?.id ?? null);
      const datasets = block.datasets.filter((name) => names.includes(name));
      return { ...block, chart, variables: chart === null && variables.length === 0 ? stocksOf(result, 1) : variables, datasets };
    }
    case "numbers": {
      const variables = present(block.variables);
      return { ...block, dataset, variables: variables.length > 0 ? variables : stocksOf(result, 3) };
    }
    case "sliders": {
      const possible = slidable(result);
      const constants = block.constants.filter((id) => possible.includes(id));
      const variables = present(block.variables);
      return {
        ...block,
        constants: constants.length > 0 ? constants : defaultDecisions(definition, possible, 2),
        variables: variables.length > 0 ? variables : stocksOf(result, 1),
      };
    }
    case "map":
      return { ...block, dataset, map: result.maps.some((item) => item.id === block.map) ? block.map : (result.maps[0]?.id ?? "") };
  }
}

/** What is missing in a block, or null when it can be saved. */
export function blockProblem(block: Block): string | null {
  if (block.kind === "text") return block.markdown.trim() === "" ? "Write something, or delete this block." : null;
  if (block.run_id === "") return "Choose a run.";
  if (block.kind === "chart" && block.chart === null && block.variables.length === 0) return "Choose a chart or variables.";
  if (block.kind === "numbers" && block.variables.length === 0) return "Choose at least one variable.";
  if (block.kind === "sliders" && block.constants.length === 0) return "Choose at least one constant to move.";
  if (block.kind === "sliders" && block.variables.length === 0) return "Choose at least one variable to draw.";
  if (block.kind === "map" && block.map === "") return "This run has no map. Choose another run.";
  return null;
}

/** The charts of a chart block. Chosen variables with different units get a chart each. */
export function specsOf(block: Pick<Extract<Block, { kind: "chart" }>, "chart" | "variables">, result: SimulateResult, labels: LabelLookup): PanelSpec[] {
  if (block.chart !== null) return chartsOf(result).filter((spec) => spec.id === block.chart);
  return specsFor(block.variables, result, labels);
}

export function specsFor(variables: readonly string[], result: SimulateResult, labels: LabelLookup): PanelSpec[] {
  const names = expandNames(variables, Object.keys(result.datasets[0]?.series ?? {}));
  return groupByUnit(names, labels).map(({ unit, names: members }) => ({
    id: null,
    title: members.length === 1 ? labels(members[0]!).label : members.length <= 3 ? members.map((id) => labels(id).label).join(", ") : unit || "Chosen variables",
    kind: "line",
    x: "time",
    y: members,
  }));
}

/** The block for a chart as a run page shows it, or null if a story cannot hold it. */
export function blockForPanel(panel: Panel, runId: string, shown: readonly string[], all: readonly string[]): Block | null {
  const base = { kind: "chart" as const, run_id: runId, datasets: shown.length === all.length ? [] : [...shown], caption: "" };
  const whole = { ...base, chart: panel.chartId, variables: [] };
  if (panel.series.some((series) => series.x)) return panel.chartId === null ? null : whole;
  if (shown.length === 1) return panel.chartId === null ? { ...base, chart: null, variables: panel.series.map((series) => series.key) } : whole;
  // With several scenarios a chart of the model is split, and this panel shows one of its variables.
  return { ...base, chart: null, variables: [panel.id.slice(panel.id.indexOf(":") + 1)] };
}

/* Editing ------------------------------------------------------------------ */

/** A block with a key that stays the same while blocks move. */
export type Entry = { key: string; block: Block };

let serial = 0;
export const entryOf = (block: Block): Entry => ({ key: `block-${(serial += 1)}`, block });

export function moveEntry<T>(items: readonly T[], from: number, to: number): readonly T[] {
  if (from === to || to < 0 || to >= items.length || from < 0 || from >= items.length) return items;
  const next = [...items];
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}

/** Where a dragged card goes: past a neighbour once its leading edge has crossed the middle of it. */
export function dropPlace(middles: readonly number[], from: number, edge: number): number {
  let place = from;
  while (place + 1 < middles.length && edge > middles[place + 1]!) place += 1;
  if (place === from) while (place > 0 && edge < middles[place - 1]!) place -= 1;
  return place;
}

export const bodyOf = (story: Pick<Story, "title" | "description" | "blocks">): StoryBody => ({
  title: story.title.trim(),
  description: story.description.trim(),
  blocks: story.blocks,
});

/** Change of a value over a run, in words. */
export function changeInWords(initial: number, final: number): string {
  if (initial === final) return "unchanged since the start";
  const difference = final - initial;
  if (initial === 0 || Math.sign(initial) !== Math.sign(final)) return `${formatNumber(initial)} at the start`;
  return `${difference > 0 ? "up" : "down"} ${formatNumber((Math.abs(difference) / Math.abs(initial)) * 100, 3)}% from ${formatNumber(initial)}`;
}

/** Scenario that the sliders of a story start from: changed constants of the run count, other scenarios do not. */
export function sliderBase(run: Pick<Run, "request">, result: SimulateResult): Dataset {
  const changed = Object.keys((run.request.overrides as object | null | undefined) ?? {}).length > 0;
  return result.datasets.find((item) => item.name === (changed ? "custom" : "base")) ?? result.datasets[0]!;
}

/** The run again with some constants moved. All its constants are sent, so that only the moved ones differ. */
export function sliderRequest(run: Pick<Run, "request">, doc: SourceDocument, start: Dataset, moved: Record<string, number>, variables: readonly string[]): LiveRequest {
  const time = run.request.time as TimeOverrides | null | undefined;
  const decisions = run.request.decisions as Decisions | null | undefined;
  return {
    source: doc.source,
    format: doc.format,
    overrides: { ...start.parameters, ...moved },
    variables: [...variables],
    max_points: 600,
    ...(time ? { time } : {}),
    ...(decisions ? { decisions } : {}),
  };
}
