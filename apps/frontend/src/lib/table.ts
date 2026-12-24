/** Points of a table function, sorted by input. */
export type TablePoint = readonly [number, number];
type Range = readonly [number, number];

export function readPoints(value: unknown): TablePoint[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item: unknown) => {
    if (!Array.isArray(item)) return [];
    const [x, y] = item as unknown[];
    return typeof x === "number" && typeof y === "number" ? [[x, y] as const] : [];
  });
}

/** Moves a point; its input stays between those of its neighbours, so that the order holds. */
export function movePoint(points: readonly TablePoint[], index: number, [x, y]: TablePoint): TablePoint[] {
  const low = points[index - 1]?.[0] ?? -Infinity;
  const high = points[index + 1]?.[0] ?? Infinity;
  return points.map((point, at) => (at === index ? [Math.min(high, Math.max(low, x)), y] : point));
}

export function addPoint(points: readonly TablePoint[], point: TablePoint): { points: TablePoint[]; index: number } {
  const after = points.findIndex(([x]) => x > point[0]);
  const index = after === -1 ? points.length : after;
  return { points: points.toSpliced(index, 0, point), index };
}

/** Ranges of a chart with some room around the points. */
export function plotRange(points: readonly TablePoint[]): { x: Range; y: Range } {
  const around = (values: number[], room: number): Range => {
    const min = Math.min(...values);
    const max = Math.max(...values);
    const pad = (max - min) * room || Math.abs(max) * 0.5 || 1;
    return [min - pad, max + pad];
  };
  if (points.length === 0) return { x: [0, 1], y: [0, 1] };
  return { x: around(points.map(([x]) => x), 0.08), y: around(points.map(([, y]) => y), 0.12) };
}

/** Round numbers inside a range. */
export function axisTicks([min, max]: Range, count = 4): number[] {
  const rough = (max - min) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((factor) => factor * power).find((size) => size >= rough)!;
  const first = Math.ceil(min / step);
  return Array.from({ length: Math.floor(max / step) - first + 1 }, (_, index) => Number(((first + index) * step).toPrecision(10)));
}

/** The function as the engine evaluates it, for a line across the whole chart. */
export function curveOf(points: readonly TablePoint[], mode: string, [min, max]: Range): TablePoint[] {
  const [first] = points;
  const last = points.at(-1);
  if (!first || !last) return [];
  if (mode === "hold") {
    const steps = points.flatMap<TablePoint>(([x, y], index) => (index === 0 ? [[x, y]] : [[x, points[index - 1]![1]], [x, y]]));
    return [[min, first[1]], ...steps, [max, last[1]]];
  }
  const slope = (a: TablePoint, b: TablePoint) => (b[0] === a[0] ? 0 : (b[1] - a[1]) / (b[0] - a[0]));
  const extend = mode === "extrapolate" && points.length > 1;
  const start = extend ? first[1] + slope(first, points[1]!) * (min - first[0]) : first[1];
  const end = extend ? last[1] + slope(points.at(-2)!, last) * (max - last[0]) : last[1];
  return [[min, start], ...points, [max, end]];
}
