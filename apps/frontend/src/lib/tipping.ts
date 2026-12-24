import type { Stability, Tipping } from "./api";

export type Line = "solid" | "dashed" | "dotted";
export const LINE_OF: Record<Stability, Line> = { stable: "solid", unstable: "dashed", saddle: "dashed", neutral: "dotted" };

type Branch = Tipping["branches"][number];
export type Segment = { line: Line; points: [number, number][] };

/** A tipping point itself is neutral; alone it is no stretch of its own but belongs to the line before it. */
export const settled = (stability: readonly Stability[]): Stability[] =>
  stability.map((kind, index) => {
    const [before, after] = [stability[index - 1], stability[index + 1]];
    return kind === "neutral" && before !== "neutral" && after !== "neutral" ? (before ?? after ?? kind) : kind;
  });

/** A branch cut where its stability changes. Neighbouring pieces share a point, so that no gap opens. */
export function segmentsOf({ parameter, values, stability }: Branch, stock: string): Segment[] {
  const segments: Segment[] = [];
  const kinds = settled(stability);
  parameter.forEach((at, index) => {
    const value = values[stock]?.[index];
    if (value === undefined || value === null || !Number.isFinite(value)) return;
    const line = LINE_OF[kinds[index] ?? "neutral"];
    const point: [number, number] = [at, value];
    const last = segments.at(-1);
    if (last?.line === line) last.points.push(point);
    else {
      if (last) last.points.push(point);
      segments.push({ line, points: [point] });
    }
  });
  return segments;
}

export type Crossing = { value: number; stability: Stability };

/** Points of balance at one value of the constant, highest first. A branch that turns back is met twice. */
export function balancesAt(tipping: Pick<Tipping, "branches">, stock: string, at: number): Crossing[] {
  const found: Crossing[] = [];
  for (const { parameter, values, stability } of tipping.branches) {
    const heights = values[stock] ?? [];
    for (let index = 1; index < parameter.length; index += 1) {
      const [from, to] = [parameter[index - 1]!, parameter[index]!];
      // Half-open, so that a point shared by two pieces counts once.
      const inside = from < to ? at >= from && at < to : at <= from && at > to;
      const end = index === parameter.length - 1 && at === to;
      if (from === to || !(inside || end)) continue;
      const share = (at - from) / (to - from);
      found.push({ value: heights[index - 1]! + share * (heights[index]! - heights[index - 1]!), stability: stability[share < 0.5 ? index - 1 : index]! });
    }
  }
  return found.sort((a, b) => b.value - a.value);
}

/** Lowest and highest value of the lasting oscillation at one value of the constant. */
export function cycleAt(cycles: Tipping["cycles"], stock: string, at: number): { low: number; high: number } | null {
  if (!cycles) return null;
  const order = cycles.parameter.map((_, index) => index).sort((a, b) => cycles.parameter[a]! - cycles.parameter[b]!);
  const next = order.findIndex((index) => cycles.parameter[index]! >= at);
  if (next === -1) return null;
  const [low, high] = [cycles.low[stock], cycles.high[stock]];
  if (!low || !high) return null;
  const b = order[next]!;
  if (cycles.parameter[b] === at) return { low: low[b]!, high: high[b]! };
  if (next === 0) return null;
  const a = order[next - 1]!;
  const share = (at - cycles.parameter[a]!) / (cycles.parameter[b]! - cycles.parameter[a]!);
  return { low: low[a]! + share * (low[b]! - low[a]!), high: high[a]! + share * (high[b]! - high[a]!) };
}

export const POINT_KINDS: Record<Tipping["points"][number]["kind"], { name: string; meaning: string; symbol: string }> = {
  fold: { name: "Tipping point", meaning: "A stable state disappears here: past it the model jumps elsewhere, and going back takes more than undoing the change.", symbol: "triangle" },
  hopf: { name: "Start of oscillation", meaning: "Here the model changes between settling down and swinging on.", symbol: "diamond" },
  branch: { name: "Crossing", meaning: "Two states of balance meet here and exchange their stability.", symbol: "rect" },
};
