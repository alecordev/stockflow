import type { Dataset, Definition, MapSpec, Series } from "./api";
import { humanize } from "./names";
import { asList, asRecord, asText, type Fields } from "./references";
import { listItems } from "./structure";

/** Geometry and scales of maps: results drawn at the places of an array's elements. No tiles, no requests. */

export type Coordinates = MapSpec["coordinates"];
export type Position = [x: number, y: number];
export type Frame = { width: number; height: number; margin: number };
export type Projection = { to: (place: Position) => Position; from: (pixel: Position) => Position };

const RADIANS = Math.PI / 180;

/**
 * Fits places into a frame with one scale for both directions. Longitudes are shortened by the cosine of
 * the middle latitude (equirectangular projection), so that shapes look right there; north is up.
 */
export function fitProjection(points: readonly Position[], coordinates: Coordinates, frame: Frame): Projection {
  const xs = points.map(([x]) => x);
  const ys = points.map(([, y]) => y);
  // Not Math.min(...xs): outlines may have more points than a call may have arguments.
  const range = (values: readonly number[]) =>
    values.reduce<Domain>(([low, high], value) => [Math.min(low, value), Math.max(high, value)], [Infinity, -Infinity]);
  const [left, right] = range(xs);
  const [bottom, top] = range(ys);
  if (points.length === 0) return fitProjection([[0, 0]], coordinates, frame);
  const squeeze = coordinates === "geographic" ? Math.max(0.01, Math.cos(((bottom + top) / 2) * RADIANS)) : 1;
  const inner = { width: frame.width - 2 * frame.margin, height: frame.height - 2 * frame.margin };
  const across = (right - left) * squeeze;
  const up = top - bottom;
  const scale = across === 0 && up === 0 ? 1 : Math.min(across > 0 ? inner.width / across : Infinity, up > 0 ? inner.height / up : Infinity);
  const [cx, cy] = [(left + right) / 2, (bottom + top) / 2];
  return {
    to: ([x, y]) => [frame.width / 2 + (x - cx) * squeeze * scale, frame.height / 2 - (y - cy) * scale],
    from: ([px, py]) => [cx + (px - frame.width / 2) / (squeeze * scale), cy - (py - frame.height / 2) / scale],
  };
}

export type Domain = [low: number, high: number];

/** Range over all given series. It starts at zero unless the values stay far from it. */
export function domainOf(series: readonly (Series | undefined)[]): Domain {
  let [low, high] = [Infinity, -Infinity];
  for (const values of series) {
    for (const value of values ?? []) {
      if (value === null || !Number.isFinite(value)) continue;
      low = Math.min(low, value);
      high = Math.max(high, value);
    }
  }
  if (low > high) return [0, 1];
  if (low > 0 && low < high / 2) low = 0;
  if (high < 0 && high > low / 2) high = 0;
  if (low === high) return low === 0 ? [0, 1] : low > 0 ? [0, high] : [low, 0];
  return [low, high];
}

export const shareOf = (value: number, [low, high]: Domain) => Math.min(1, Math.max(0, (value - low) / (high - low)));

const channels = (color: string) => [1, 3, 5].map((at) => Number.parseInt(color.slice(at, at + 2), 16));

/** Colour at 0..1 along the steps of a ramp. */
export function rampColor(ramp: readonly string[], share: number): string {
  const at = Math.min(1, Math.max(0, share)) * (ramp.length - 1);
  const index = Math.min(ramp.length - 2, Math.floor(at));
  const [from, to] = [channels(ramp[index]!), channels(ramp[index + 1]!)];
  return `#${from.map((value, channel) => Math.round(value + (to[channel]! - value) * (at - index)).toString(16).padStart(2, "0")).join("")}`;
}

/** Radius for a value, so that the area of the circle grows with it. */
export const radiusOf = (value: number | null, peak: number, largest: number) =>
  value === null || peak <= 0 ? 0 : Math.sqrt(Math.max(0, value) / peak) * largest;

/** Radius that keeps most circles apart: under half the distance to the nearest neighbour, within limits. */
export function largestRadius(places: readonly Position[], low = 12, high = 34): number {
  let nearest = Infinity;
  places.forEach(([x, y], index) => {
    for (const [a, b] of places.slice(index + 1)) nearest = Math.min(nearest, Math.hypot(a - x, b - y));
  });
  return Math.min(high, Math.max(low, nearest * 0.42));
}

const fixed = (value: number) => value.toFixed(1);

/** Outline of an arrow that bends to one side, so that both directions between two places can be seen. */
export function arrowPath(from: Position, to: Position, width: number, gaps: readonly [number, number]): string {
  const [dx, dy] = [to[0] - from[0], to[1] - from[1]];
  const distance = Math.hypot(dx, dy);
  if (distance === 0) return "";
  const bend = Math.min(40, distance * 0.16);
  const middle: Position = [(from[0] + to[0]) / 2 - (dy / distance) * bend, (from[1] + to[1]) / 2 + (dx / distance) * bend];
  const toward = (start: Position, end: Position, length: number): Position => {
    const span = Math.hypot(end[0] - start[0], end[1] - start[1]) || 1;
    return [start[0] + ((end[0] - start[0]) / span) * length, start[1] + ((end[1] - start[1]) / span) * length];
  };
  // Close places leave little room between their circles.
  const squeeze = Math.min(1, (distance * 0.6) / (gaps[0] + gaps[1] || 1));
  const tail = toward(from, middle, gaps[0] * squeeze);
  const tip = toward(to, middle, gaps[1] * squeeze);
  const head = Math.min(6 + width * 1.4, distance * 0.35);
  const neck = toward(tip, middle, head);
  const normal = (a: Position, b: Position): Position => {
    const span = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    return [-(b[1] - a[1]) / span, (b[0] - a[0]) / span];
  };
  const [n0, n1, n2] = [normal(tail, middle), normal(tail, neck), normal(middle, tip)];
  const side = (point: Position, across: Position, amount: number) => `${fixed(point[0] + across[0] * amount)},${fixed(point[1] + across[1] * amount)}`;
  const half = width / 2;
  const wing = half + 2.5 + width * 0.3;
  return (
    `M${side(tail, n0, half)}Q${side(middle, n1, half)} ${side(neck, n2, half)}L${side(neck, n2, wing)}L${fixed(tip[0])},${fixed(tip[1])}` +
    `L${side(neck, n2, -wing)}L${side(neck, n2, -half)}Q${side(middle, n1, -half)} ${side(tail, n0, -half)}Z`
  );
}

/** Rings as one path; together with the even-odd rule, inner rings are holes. */
export function ringsPath(rings: readonly (readonly Position[])[], project: Projection["to"]): string {
  return rings.map((ring) => `M${ring.map((point) => project(point).map(fixed).join(",")).join("L")}Z`).join("");
}

export const MAX_ARROWS = 60;

export type MapScales = {
  color: Domain;
  /** Largest size and largest flow over the whole run; 0 when there are none. */
  size: number;
  flow: number;
  /** Flows that are drawn: the strongest ones when there are too many. */
  flows: MapSpec["flows"];
  omitted: number;
};

/** Scales over all times and scenarios of a run, so that colours and widths can be compared. */
export function mapScales(map: MapSpec, datasets: readonly Pick<Dataset, "series">[]): MapScales {
  const all = (ids: readonly (string | null)[]) => datasets.flatMap(({ series }) => ids.map((id) => (id === null ? undefined : series[id])));
  const peak = (ids: readonly (string | null)[]) => {
    const [low, high] = domainOf(all(ids));
    return ids.some((id) => id !== null) ? Math.max(Math.abs(low), Math.abs(high)) : 0;
  };
  const known = map.flows.filter(({ from, to }) => from !== to);
  const strength = new Map(known.map((flow) => [flow, peak([flow.variable])]));
  const flows = known.length > MAX_ARROWS ? [...known].sort((a, b) => strength.get(b)! - strength.get(a)!).slice(0, MAX_ARROWS) : known;
  return {
    color: domainOf(all(map.places.map((place) => place.color))),
    size: peak(map.places.map((place) => place.size)),
    flow: Math.max(0, ...strength.values()),
    flows,
    omitted: known.length - flows.length,
  };
}

/* Maps in the document of a model ------------------------------------------ */

export type MapDraft = {
  title: string;
  dimension: string;
  coordinates: Coordinates;
  color: string;
  size: string;
  flows: string;
  places: Record<string, [number | undefined, number | undefined]>;
  shapes: Record<string, Position[][]>;
};

export const dimensionsOf = (definition: Definition): Record<string, string[]> =>
  Object.fromEntries(Object.entries(asRecord(definition.dimensions)).map(([id, names]) => [id, asList(names).map(String)]));

export const readMaps = (definition: Definition): { name: string; title: string }[] =>
  Object.entries(asRecord(definition.maps)).map(([name, raw]) => ({ name, title: asText(asRecord(raw).title) || humanize(name) }));

/** Variables that a map of this dimension can show, and flows whose ends all have places. */
export function mapChoices(definition: Definition, dimension: string): { values: string[]; flows: string[] } {
  const dimensions = dimensionsOf(definition);
  const places = new Set(dimensions[dimension]);
  const items = listItems(definition)
    .filter((item) => item.kind !== "lookup" && item.kind !== "data")
    .map((item) => ({ id: item.id, kind: item.kind, dims: asList(item.fields.dims).map(String) }));
  return {
    values: items.filter(({ kind, dims }) => kind !== "constant" && dims.length === 1 && dims[0] === dimension).map(({ id }) => id),
    flows: items
      .filter(({ kind, dims }) => kind !== "constant" && dims.length === 2 && dims.every((dim) => (dimensions[dim] ?? []).every((name) => places.has(name))))
      .map(({ id }) => id),
  };
}

const round = (value: number, digits: number) => Number(value.toFixed(digits));

/** Elements on a circle, as a start that a person changes. */
function circle(elements: readonly string[]): MapDraft["places"] {
  return Object.fromEntries(
    elements.map((name, index) => {
      const angle = Math.PI / 2 - (2 * Math.PI * index) / elements.length;
      return [name, elements.length === 1 ? [0, 0] : [round(10 * Math.cos(angle), 1), round(10 * Math.sin(angle), 1)]];
    }),
  );
}

export function newMap(definition: Definition, dimension?: string): MapDraft {
  const dimensions = dimensionsOf(definition);
  const chosen = dimension ?? Object.keys(dimensions).find((id) => mapChoices(definition, id).values.length > 0) ?? Object.keys(dimensions)[0] ?? "";
  const { values } = mapChoices(definition, chosen);
  return { title: "", dimension: chosen, coordinates: "plane", color: values[0] ?? "", size: "", flows: "", places: circle(dimensions[chosen] ?? []), shapes: {} };
}

export function readMap(definition: Definition, name: string): MapDraft {
  const fields = asRecord(asRecord(definition.maps)[name]);
  const dimension = asText(fields.dimension);
  const places = asRecord(fields.places);
  const number = (value: unknown) => (typeof value === "number" ? value : undefined);
  return {
    title: asText(fields.title),
    dimension,
    coordinates: fields.coordinates === "plane" ? "plane" : "geographic",
    color: asText(fields.color),
    size: asText(fields.size),
    flows: asText(fields.flows),
    places: Object.fromEntries(
      (dimensionsOf(definition)[dimension] ?? Object.keys(places)).map((id) => [id, [number(asList(places[id])[0]), number(asList(places[id])[1])]]),
    ),
    shapes: Object.fromEntries(Object.entries(asRecord(fields.shapes)).map(([id, rings]) => [id, rings as Position[][]])),
  };
}

export type Issues = { title?: string; color?: string; places?: string };

/** What is missing before a map can be stored. */
export function mapProblems(draft: MapDraft): Issues {
  const open = Object.entries(draft.places).filter(([, [x, y]]) => x === undefined || y === undefined).map(([name]) => name);
  const outside =
    draft.coordinates === "geographic" &&
    Object.values(draft.places).some(([x, y]) => Math.abs(x ?? 0) > 360 || Math.abs(y ?? 0) > 90);
  return {
    ...(draft.title.trim() === "" ? { title: "Give the map a title." } : {}),
    ...(draft.color === "" ? { color: "Choose the variable that colours the places." } : {}),
    ...(open.length > 0
      ? { places: `Give a position to ${open.join(", ")}.` }
      : outside
        ? { places: "Latitudes lie between −90 and 90. Choose “Plane” for other coordinates." }
        : {}),
  };
}

/** Puts a map into the document, under its old name or a new one made from the title. */
export function writeMap(definition: Definition, name: string, draft: MapDraft): Definition {
  const old = asRecord(asRecord(definition.maps)[name]);
  const { size: _size, flows: _flows, shapes: _shapes, ...kept } = old;
  const shapes = Object.fromEntries(Object.entries(draft.shapes).filter(([id]) => id in draft.places));
  const next: Fields = {
    ...kept,
    title: draft.title.trim(),
    dimension: draft.dimension,
    coordinates: draft.coordinates,
    color: draft.color,
    ...(draft.size ? { size: draft.size } : {}),
    ...(draft.flows ? { flows: draft.flows } : {}),
    places: draft.places,
    ...(Object.keys(shapes).length > 0 ? { shapes } : {}),
  };
  return { ...definition, maps: { ...asRecord(definition.maps), [name]: next } };
}

export function removeEntry(definition: Definition, section: "maps" | "dashboards", name: string): Definition {
  const { [name]: _gone, ...items } = asRecord(definition[section]);
  const { [section]: _old, ...rest } = definition;
  return Object.keys(items).length > 0 ? { ...rest, [section]: items } : rest;
}
