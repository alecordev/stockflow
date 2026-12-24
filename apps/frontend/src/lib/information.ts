import type { InformationResult } from "./api";
import { MAX_SERIES } from "./chart-theme";
import { formatNumber } from "./format";

type Options = InformationResult["options"];
type Curve = InformationResult["curves"][string];
export type SlottedOption = Options[number] & { slot: number };

/** Options with their fixed colours; when there are too many to tell apart, the best ones. */
export function drawnOptions({ options, objective }: Pick<InformationResult, "options" | "objective">): SlottedOption[] {
  const sign = objective.goal === "maximize" ? 1 : -1;
  const kept = new Set([...options].sort((a, b) => sign * (b.mean - a.mean)).slice(0, MAX_SERIES));
  return options.filter((option) => kept.has(option)).map((option, slot) => ({ ...option, slot }));
}

export type Stretch = { from: number; to: number; option: string };

/** Which option is expected to be best along the values of one constant. Crossings are interpolated. */
export function bestAlong({ x, options }: Curve, goal: "maximize" | "minimize"): Stretch[] {
  const names = Object.keys(options);
  const sign = goal === "maximize" ? 1 : -1;
  const value = (name: string, index: number) => sign * options[name]![index]!;
  const stretches: Stretch[] = [];
  x.forEach((at, index) => {
    const best = names.reduce((leader, name) => (value(name, index) > value(leader, index) ? name : leader), names[0]!);
    const last = stretches.at(-1);
    if (!last) stretches.push({ from: at, to: at, option: best });
    else if (last.option === best) last.to = at;
    else {
      const before = value(last.option, index - 1) - value(best, index - 1);
      const after = value(best, index) - value(last.option, index);
      const crossing = x[index - 1]! + (before + after > 0 ? before / (before + after) : 0.5) * (at - x[index - 1]!);
      last.to = crossing;
      stretches.push({ from: crossing, to: at, option: best });
    }
  });
  return stretches;
}

/** "Careful is best below 0.03, Fertile above it." */
export function switchText(stretches: readonly Stretch[], title: (name: string) => string, unit: string): string {
  const [first, second, ...more] = stretches;
  if (!first) return "";
  if (!second) return `${title(first.option)} is best over the whole range, so knowing the value would not change the choice.`;
  const write = (value: number) => `${formatNumber(value, 3)}${unit ? ` ${unit}` : ""}`;
  if (more.length === 0) return `${title(first.option)} is best below ${write(second.from)}, ${title(second.option)} above it.`;
  const middle = stretches.slice(1, -1).map((item) => `${title(item.option)} from ${write(item.from)} to ${write(item.to)}`);
  const last = stretches.at(-1)!;
  return `${title(first.option)} is best below ${write(first.to)}, ${middle.join(", ")}, and ${title(last.option)} above ${write(last.from)}.`;
}

export type WorthRow = { id: string; value: number; low: number; high: number; share: number; worthless: boolean };

/** Constants by the value of knowing them. An interval that reaches zero means that it may be worth nothing. */
export function worthRows(parameters: InformationResult["parameters"]): { rows: WorthRow[]; scale: number } {
  const rows = Object.entries(parameters)
    .map(([id, item]) => ({ id, ...item, worthless: item.low <= 0 }))
    .sort((a, b) => b.value - a.value);
  return { rows, scale: Math.max(0, ...rows.flatMap((row) => [row.value, row.high])) || 1 };
}
