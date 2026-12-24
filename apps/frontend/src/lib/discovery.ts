import type { DiscoverResult, DiscoveryBox } from "./api";
import { formatNumber, formatPercent, plural } from "./format";
import type { LabelLookup } from "./names";

const REDUCED: Record<string, string> = {
  final: "final value of",
  mean: "average of",
  min: "lowest value of",
  max: "highest value of",
  integral: "total over time of",
};

type Limits = { min: number | null; max: number | null };

/** "above 5", "below 9", or "between 5 and 9". */
export function limitText({ min, max }: Limits): string {
  if (min !== null && max !== null) return `between ${formatNumber(min)} and ${formatNumber(max)}`;
  if (min !== null) return `above ${formatNumber(min)}`;
  if (max !== null) return `below ${formatNumber(max)}`;
  return "at any value";
}

/** "lowest value of Prey below 5" */
export const outcomeText = ({ label, reduce, min, max }: Pick<DiscoverResult["outcome"], "label" | "reduce" | "min" | "max">): string =>
  `${REDUCED[reduce] ?? `${reduce} of`} ${label} ${limitText({ min, max })}`;

/** A limit with a larger p-value may well be chance. */
export const DOUBTFUL = 0.05;

export type Condition = { id: string; label: string; unit: string; text: string; doubtful: boolean };

/** The limits of a box as parts of a sentence, surest first. */
export function conditionsOf(box: DiscoveryBox, labels: LabelLookup): Condition[] {
  return Object.entries(box.limits)
    .filter(([, limit]) => limit.min !== null || limit.max !== null)
    .sort(([, a], [, b]) => a.p_value - b.p_value)
    .map(([id, limit]) => ({ id, ...labels(id), text: limitText(limit), doubtful: limit.p_value > DOUBTFUL }));
}

/** "Demand above 120 and Delay above 6" */
export function boxSentence(box: DiscoveryBox, labels: LabelLookup): string {
  const parts = conditionsOf(box, labels).map((item) => `${item.label} ${item.text}${item.unit ? ` ${item.unit}` : ""}`);
  if (parts.length === 0) return "Under any conditions";
  return parts.length === 1 ? parts[0]! : `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}`;
}

/** What coverage and density mean, in counts of this analysis. */
export function boxQuality(box: DiscoveryBox, result: Pick<DiscoverResult, "of_interest" | "samples">): { coverage: string; density: string } {
  const all = result.samples.of_interest.length;
  const usual = all > 0 ? result.of_interest / all : 0;
  return {
    coverage: `These conditions hold in ${formatPercent(box.coverage)} of the ${plural(result.of_interest, "run")} with the outcome.`,
    density: `Where they hold, the outcome follows in ${formatPercent(box.density)} of the ${plural(box.runs, "run")}, against ${formatPercent(usual)} of all runs.`,
  };
}

/** Why there is no box, or null when there is one. */
export function noBoxReason({ boxes, of_interest, samples }: Pick<DiscoverResult, "boxes" | "of_interest" | "samples">): { title: string; text: string } | null {
  if (boxes.length > 0) return null;
  const all = samples.of_interest.length;
  if (of_interest === 0) {
    return {
      title: "The outcome never happened",
      text: "No run had it, so there are no conditions to find. Allow the constants a wider range, or make the outcome less extreme.",
    };
  }
  if (of_interest >= all) {
    return {
      title: "The outcome always happened",
      text: "Every run had it, whatever the conditions. Make the outcome stricter, or allow the constants a wider range.",
    };
  }
  return {
    title: "No simple conditions explain the outcome",
    text: `It happened in ${of_interest} of ${all} runs, but no range of the constants holds clearly more of them than the rest. More runs may help; otherwise the outcome depends on a mix of constants that ranges cannot describe.`,
  };
}

export type RangeBar = {
  id: string;
  label: string;
  unit: string;
  importance: number;
  min: number;
  max: number;
  /** Ends of the limited part in percent of the whole range; null when the box leaves the constant free. */
  part: { from: number; to: number } | null;
  text: string;
  doubtful: boolean;
};

/** Every varied constant with its sampled range and the part that belongs to the box. */
export function rangeBars(result: Pick<DiscoverResult, "samples" | "importance">, box: DiscoveryBox | undefined, labels: LabelLookup): RangeBar[] {
  return Object.entries(result.samples.parameters)
    .map(([id, values]) => {
      const { min, max } = extentOf(values);
      const limit = box?.limits[id];
      const share = (value: number) => Math.min(100, Math.max(0, ((value - min) / (max - min || 1)) * 100));
      const limited = limit !== undefined && (limit.min !== null || limit.max !== null);
      return {
        id,
        ...labels(id),
        importance: result.importance[id] ?? 0,
        min,
        max,
        part: limited ? { from: share(limit.min ?? min), to: share(limit.max ?? max) } : null,
        text: limited ? limitText(limit) : "any value",
        doubtful: limited && limit.p_value > DOUBTFUL,
      };
    })
    .sort((a, b) => Number(b.part !== null) - Number(a.part !== null) || b.importance - a.importance);
}

export function extentOf(values: readonly number[]): { min: number; max: number } {
  return values.reduce(({ min, max }, value) => ({ min: Math.min(min, value), max: Math.max(max, value) }), { min: Infinity, max: -Infinity });
}

/** The two constants to draw against each other: those that the box limits first, then by importance. */
export function mainParameters(result: Pick<DiscoverResult, "samples" | "importance">, box: DiscoveryBox | undefined): string[] {
  const limited = (id: string) => Number(box?.limits[id] !== undefined);
  return Object.keys(result.samples.parameters)
    .sort((a, b) => limited(b) - limited(a) || (result.importance[b] ?? 0) - (result.importance[a] ?? 0))
    .slice(0, 2);
}
