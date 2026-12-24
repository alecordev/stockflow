export type Bin = { from: number; to: number; count: number };

/** Equal-width bins; the last bin includes its upper edge. */
export function histogram(values: readonly number[], binCount?: number): Bin[] {
  const finite = values.filter((value) => Number.isFinite(value));
  if (finite.length === 0) return [];
  const min = finite.reduce((low, value) => Math.min(low, value), Infinity);
  const max = finite.reduce((high, value) => Math.max(high, value), -Infinity);
  if (min === max) return [{ from: min, to: max, count: finite.length }];
  const count = binCount ?? Math.min(40, Math.max(6, Math.ceil(Math.sqrt(finite.length))));
  const width = (max - min) / count;
  const bins = Array.from({ length: count }, (_, index) => ({
    from: min + index * width,
    to: index === count - 1 ? max : min + (index + 1) * width,
    count: 0,
  }));
  for (const value of finite) bins[Math.min(count - 1, Math.floor((value - min) / width))]!.count += 1;
  return bins;
}
