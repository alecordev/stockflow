import type { Loops, LoopScore } from "./api";
import { baseName } from "./names";

export const MAX_LOOPS = 8;

export type LoopSeries = {
  /** Loop id, or "other" for the sum of the weaker ones. */
  id: string;
  name: string;
  slot: number | null;
  scores: number[];
  share: number;
  nodes: string[];
  polarity: LoopScore["polarity"];
};

/** The strongest loops in fixed colour order, and the rest as one neutral series of each sign. */
export function planLoops(loops: Loops): { shown: LoopSeries[]; others: { positive: number[]; negative: number[] } | null } {
  const ranked = [...loops.loops].sort((a, b) => b.share - a.share);
  const counts = { R: 0, B: 0, "?": 0 };
  const shown = ranked.slice(0, MAX_LOOPS).map<LoopSeries>((loop, slot) => {
    counts[loop.polarity] += 1;
    return { ...loop, slot, name: `${loop.polarity === "?" ? "U" : loop.polarity}${counts[loop.polarity]}` };
  });
  const rest = ranked.slice(MAX_LOOPS);
  if (rest.length === 0) return { shown, others: null };
  const sum = (sign: 1 | -1) =>
    loops.time.values.map((_, index) =>
      rest.reduce((total, loop) => total + (Math.sign(loop.scores[index] ?? 0) === sign ? loop.scores[index]! : 0), 0),
    );
  return { shown, others: { positive: sum(1), negative: sum(-1) } };
}

/** The loop with the largest share at a time step, or null when nothing changes there. */
export function dominantAt(shown: readonly LoopSeries[], index: number): LoopSeries | null {
  let best: LoopSeries | null = null;
  for (const loop of shown) {
    const strength = Math.abs(loop.scores[index] ?? 0);
    if (strength > 1e-6 && strength > Math.abs(best?.scores[index] ?? 0)) best = loop;
  }
  return best;
}

export type Phase = { from: number; to: number; loop: LoopSeries };

/** Stretches of time with the same dominant loop. */
export function dominancePhases(shown: readonly LoopSeries[], times: readonly number[]): Phase[] {
  const phases: Phase[] = [];
  times.forEach((time, index) => {
    const loop = dominantAt(shown, index);
    const last = phases.at(-1);
    if (last) last.to = time;
    if (loop && loop !== last?.loop) phases.push({ from: time, to: time, loop });
  });
  return phases;
}

/** Nodes of a loop as the diagram knows them, where one node stands for a whole array. */
export function diagramNodes(nodes: readonly string[]): string[] {
  const names = nodes.map(baseName);
  return names.filter((name, index) => name !== names[index - 1]);
}

/** "R1 leads until 4, then B1" in words; long stories are cut after some phases. */
export function dominanceOrder(phases: readonly Phase[], format: (time: number) => string, unit: string, limit = 5): string {
  const [first, ...rest] = phases;
  if (!first) return "No loop is active: the model stands still.";
  if (rest.length === 0) return `${first.loop.name} leads the whole time.`;
  const parts = [first, ...rest].slice(0, limit).map((phase, index, all) => {
    const until = index === phases.length - 1 ? "" : ` until ${format(phase.to)}`;
    return `${index === 0 ? "" : index === all.length - 1 && phases.length <= limit ? "and finally " : "then "}${phase.loop.name}${index === 0 ? " leads" : ""}${until}`;
  });
  const more = phases.length > limit ? `, and it keeps changing (${phases.length} phases)` : "";
  return `${parts.join(", ")}${unit && phases.length <= limit ? ` (time in ${unit})` : ""}${more}.`;
}
