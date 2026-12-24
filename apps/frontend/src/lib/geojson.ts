import type { Position } from "./maps";

/** Outlines from a GeoJSON file: read, matched to the elements of a dimension, and made small. */

export type Outline = { properties: Record<string, string>; polygons: Position[][][] };
export type GeoFile = { outlines: Outline[]; geographic: boolean; skipped: number };

/** Largest number of points that a map stores for all its outlines together. */
export const MAX_POINTS = 1500;

const isObject = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null && !Array.isArray(value);

function readRing(value: unknown): Position[] | null {
  if (!Array.isArray(value)) return null;
  const points: Position[] = [];
  for (const point of value as unknown[]) {
    if (!Array.isArray(point) || !Number.isFinite(point[0]) || !Number.isFinite(point[1])) return null;
    points.push([point[0] as number, point[1] as number]);
  }
  const [first, last] = [points[0], points.at(-1)];
  // GeoJSON repeats the first point at the end; our rings close by themselves.
  if (first && last && points.length > 1 && first[0] === last[0] && first[1] === last[1]) points.pop();
  return points.length >= 3 ? points : null;
}

const readPolygon = (value: unknown): Position[][] =>
  (Array.isArray(value) ? value : []).map(readRing).filter((ring) => ring !== null);

function polygonsOf(geometry: unknown): Position[][][] {
  if (!isObject(geometry)) return [];
  if (geometry.type === "Polygon") return [readPolygon(geometry.coordinates)].filter((rings) => rings.length > 0);
  if (geometry.type === "MultiPolygon" && Array.isArray(geometry.coordinates)) return geometry.coordinates.map(readPolygon).filter((rings) => rings.length > 0);
  if (geometry.type === "GeometryCollection" && Array.isArray(geometry.geometries)) return geometry.geometries.flatMap(polygonsOf);
  return [];
}

/** Reads the text of a file. Throws an error with a sentence for people when it cannot be used. */
export function readGeoJson(text: string): GeoFile {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error("This file is not JSON. Choose a GeoJSON file, usually with the ending .geojson or .json.");
  }
  if (isObject(data) && data.type === "Topology") throw new Error("This is a TopoJSON file. Convert it to GeoJSON first.");
  const entries: unknown[] = !isObject(data) ? [] : data.type === "FeatureCollection" && Array.isArray(data.features) ? data.features : [data];
  const outlines: Outline[] = [];
  for (const entry of entries) {
    if (!isObject(entry)) continue;
    const polygons = polygonsOf(entry.type === "Feature" ? entry.geometry : entry);
    if (polygons.length === 0) continue;
    const named = { ...(isObject(entry.properties) ? entry.properties : {}), ...(entry.id === undefined ? {} : { id: entry.id }) };
    const properties = Object.entries(named).filter(([, value]) => typeof value === "string" || typeof value === "number");
    outlines.push({ properties: Object.fromEntries(properties.map(([key, value]) => [key, String(value)])), polygons });
  }
  if (outlines.length === 0) throw new Error("This file has no areas. Outlines need Polygon or MultiPolygon features.");
  const geographic = outlines.every(({ polygons }) => polygons.every((rings) => rings.every((ring) => ring.every(([x, y]) => Math.abs(x) <= 360 && Math.abs(y) <= 90))));
  return { outlines, geographic, skipped: entries.length - outlines.length };
}

/** `São Tomé` and `sao_tome` are the same name. */
export const plainName = (text: string) =>
  text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

/** Element -> positions of its outlines in the file. */
export type Matches = Map<string, number[]>;

export function matchOutlines(outlines: readonly Outline[], property: string, elements: readonly { name: string; label: string }[]): Matches {
  const found: Matches = new Map();
  for (const { name, label } of elements) {
    const wanted = new Set([plainName(name), plainName(label)]);
    const places = outlines.flatMap(({ properties }, index) => (wanted.has(plainName(properties[property] ?? "")) ? [index] : []));
    if (places.length > 0) found.set(name, places);
  }
  return found;
}

/** Properties of the file, the one that names most elements first. */
export function rankProperties(outlines: readonly Outline[], elements: readonly { name: string; label: string }[]): { property: string; matched: number }[] {
  const names = [...new Set(outlines.flatMap(({ properties }) => Object.keys(properties)))];
  return names
    .map((property) => ({ property, matched: matchOutlines(outlines, property, elements).size }))
    .sort((a, b) => b.matched - a.matched);
}

/** Twice the signed area, and the centroid; relative to the first point to keep precision. */
function measure(ring: readonly Position[]): { area: number; centre: Position } {
  const [ox, oy] = ring[0]!;
  let [area, cx, cy] = [0, 0, 0];
  ring.forEach(([x, y], index) => {
    const [nx, ny] = ring[(index + 1) % ring.length]!;
    const [ax, ay, bx, by] = [x - ox, y - oy, nx - ox, ny - oy];
    const cross = ax * by - bx * ay;
    area += cross;
    cx += (ax + bx) * cross;
    cy += (ay + by) * cross;
  });
  return area === 0 ? { area: 0, centre: [ox, oy] } : { area, centre: [ox + cx / (3 * area), oy + cy / (3 * area)] };
}

/** Centre of the largest area, which is where a circle or a name belongs. */
export function centroid(polygons: readonly (readonly Position[][])[]): Position {
  const measured = polygons.map((rings) => measure(rings[0]!));
  return measured.reduce((best, item) => (Math.abs(item.area) > Math.abs(best.area) ? item : best)).centre;
}

/** Ramer-Douglas-Peucker on a closed ring, without recursion because outlines may have 100,000 points. */
export function simplifyRing(ring: readonly Position[], tolerance: number): Position[] {
  if (ring.length <= 4 || tolerance <= 0) return [...ring];
  // The ring is cut at the point farthest from the first, so that both halves are open lines.
  let far = 0;
  let most = -1;
  ring.forEach(([x, y], index) => {
    const distance = (x - ring[0]![0]) ** 2 + (y - ring[0]![1]) ** 2;
    if (distance > most) [most, far] = [distance, index];
  });
  const closed = [...ring, ring[0]!];
  const keep = new Uint8Array(closed.length);
  keep[0] = keep[far] = keep[closed.length - 1] = 1;
  const open: [number, number][] = [[0, far], [far, closed.length - 1]];
  while (open.length > 0) {
    const [from, to] = open.pop()!;
    const [[ax, ay], [bx, by]] = [closed[from]!, closed[to]!];
    const [dx, dy] = [bx - ax, by - ay];
    const span = dx * dx + dy * dy;
    let worst = tolerance * tolerance;
    let at = -1;
    for (let index = from + 1; index < to; index += 1) {
      const [x, y] = closed[index]!;
      const share = span === 0 ? 0 : Math.min(1, Math.max(0, ((x - ax) * dx + (y - ay) * dy) / span));
      const distance = (x - ax - share * dx) ** 2 + (y - ay - share * dy) ** 2;
      if (distance > worst) [worst, at] = [distance, index];
    }
    if (at === -1) continue;
    keep[at] = 1;
    open.push([from, at], [at, to]);
  }
  return closed.slice(0, -1).filter((_, index) => keep[index] === 1);
}

/** Positions in a row below the outlines, for elements that no outline fits and that a person places next. */
export function rowBelow(names: readonly string[], places: Record<string, Position>): Record<string, Position> {
  const points = Object.values(places);
  const [xs, ys] = [points.map(([x]) => x), points.map(([, y]) => y)];
  const [left, right, bottom] = [Math.min(...xs), Math.max(...xs), Math.min(...ys)];
  const width = Math.max(right - left, (Math.max(...ys) - bottom) || 0) || 1;
  const middle = (left + right) / 2;
  const tidy = (value: number) => Number(value.toPrecision(6));
  return Object.fromEntries(
    names.map((name, index) => [name, [tidy(middle + width * ((index + 0.5) / names.length - 0.5)), tidy(bottom - width / 4)] as Position]),
  );
}

const count = (shapes: Iterable<Position[][]>) => [...shapes].reduce((sum, rings) => sum + rings.reduce((inner, ring) => inner + ring.length, 0), 0);

/**
 * Outlines and centres for the matched elements. Every outline is simplified with the same tolerance, the
 * smallest that keeps the total under `limit`; islands too small to see are left out.
 */
export function outlinesFor(outlines: readonly Outline[], matches: Matches, limit = MAX_POINTS): { shapes: Record<string, Position[][]>; places: Record<string, Position>; points: number } {
  const chosen = [...matches].map(([name, indices]) => ({ name, polygons: indices.flatMap((index) => outlines[index]!.polygons) }));
  const corners = chosen.flatMap(({ polygons }) => polygons.flatMap((rings) => rings[0]!));
  let [left, right, bottom, top] = [Infinity, -Infinity, Infinity, -Infinity];
  for (const [x, y] of corners) [left, right, bottom, top] = [Math.min(left, x), Math.max(right, x), Math.min(bottom, y), Math.max(top, y)];
  const extent = Math.max(right - left, top - bottom, 0);
  const digits = Math.min(8, Math.max(0, 4 - Math.floor(Math.log10(extent || 1))));
  const round = (value: number) => Number(value.toFixed(digits));
  const smallest = (extent / 400) ** 2;

  const reduce = (tolerance: number) =>
    new Map(
      chosen.map(({ name, polygons }) => {
        const largest = polygons.reduce((best, rings) => Math.max(best, Math.abs(measure(rings[0]!).area)), 0);
        const rings = polygons.flatMap((polygon) =>
          polygon.filter((ring) => {
            const area = Math.abs(measure(ring).area);
            return area === largest || area > smallest;
          }),
        );
        return [name, rings.map((ring) => simplifyRing(ring, tolerance)).filter((ring) => ring.length >= 3)] as const;
      }),
    );
  let result = reduce(0);
  if (count(result.values()) > limit) {
    let [low, high] = [0, extent / 8];
    result = reduce(high);
    for (let step = 0; step < 14; step += 1) {
      const middle = (low + high) / 2;
      const tried = reduce(middle);
      if (count(tried.values()) > limit) low = middle;
      else [high, result] = [middle, tried];
    }
  }
  const tidy = (ring: Position[]) => ring.map(([x, y]) => [round(x), round(y)] as Position);
  return {
    shapes: Object.fromEntries([...result].map(([name, rings]) => [name, rings.map(tidy)])),
    places: Object.fromEntries(chosen.map(({ name, polygons }) => [name, centroid(polygons).map(round) as Position])),
    points: count(result.values()),
  };
}
