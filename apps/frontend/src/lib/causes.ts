import type { Causes, Series } from "./api";
import { formatNumber } from "./format";

export type CauseBar = {
  /** Null for what no single input explains. */
  id: string | null;
  label: string;
  value: number;
  detail: string;
  /** Percent of the width of the plot. */
  left: number;
  width: number;
};

/** Contributions as bars around a common zero, largest first and the unexplained rest last. */
export function barsOf({ causes, other, before, after }: Causes): { bars: CauseBar[]; zero: number } {
  const scale = Math.max(Math.abs(after - before), ...causes.map((cause) => Math.abs(cause.contribution)), Math.abs(other));
  if (!(scale > 0)) return { bars: [], zero: 0 };
  // Rounding errors of the integration are not a cause.
  const matters = (value: number) => Math.abs(value) > scale * 1e-4;
  const items = causes
    .filter((cause) => matters(cause.contribution))
    .sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution))
    .map((cause) => ({
      id: cause.id as string | null,
      label: cause.label,
      value: cause.contribution,
      detail: `${cause.label} went from ${formatNumber(cause.before)} to ${formatNumber(cause.after)}`,
    }));
  if (matters(other)) {
    items.push({ id: null, label: "Joint effects", value: other, detail: "What the causes do together and none does alone" });
  }
  const low = Math.min(0, ...items.map((item) => item.value));
  const high = Math.max(0, ...items.map((item) => item.value));
  const share = (value: number) => (value / (high - low)) * 100;
  const zero = share(-low);
  const bars = items.map((item) => ({
    ...item,
    left: item.value < 0 ? zero + share(item.value) : zero,
    width: Math.abs(share(item.value)),
  }));
  return { bars, zero };
}

/** A first stretch of time worth asking about: from the start to the highest or lowest point. */
export function startRange(times: readonly number[], values: Series): { from: number; to: number } {
  const [first = 0] = times;
  const last = times.at(-1) ?? first;
  const initial = values[0] ?? 0;
  let index = 0;
  let distance = 0;
  values.forEach((value, at) => {
    if (value === null || Math.abs(value - initial) <= distance) return;
    index = at;
    distance = Math.abs(value - initial);
  });
  return { from: first, to: index === 0 ? last : times[index]! };
}
