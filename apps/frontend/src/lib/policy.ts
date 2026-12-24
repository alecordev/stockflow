import type { PolicyObjective, PolicyResult } from "./api";

const REDUCED: Record<string, string> = {
  final: "end",
  mean: "average",
  min: "lowest",
  max: "highest",
  integral: "total",
};

export const reductionText = (reduce: string): string => REDUCED[reduce] ?? reduce;

export function objectiveName(objective: PolicyObjective, label: (id: string) => string): string {
  return objective.label || `${label(objective.variable)}, ${reductionText(objective.reduce)}`;
}

/** Range of each objective over the front and the present policy. */
export function objectiveRanges({ objectives, front, baseline }: PolicyResult): { min: number; max: number }[] {
  return objectives.map((_, index) => {
    const values = [...front.map((point) => point.objectives[index]!), baseline[index]!].filter(Number.isFinite);
    return { min: Math.min(...values), max: Math.max(...values) };
  });
}

/** Height 0..1 on a parallel axis, where up is always better, whatever the goal. */
export function heightOf(value: number, range: { min: number; max: number }, goal: "maximize" | "minimize"): number {
  if (range.max === range.min) return 0.5;
  const share = (value - range.min) / (range.max - range.min);
  return goal === "maximize" ? share : 1 - share;
}
