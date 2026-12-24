import type { GraphEdge, GraphLoop, GraphNode, Kind } from "./api";

export type Point = { x: number; y: number };
export type NodeKind = Kind | "module" | "cloud";
/** Input of a diagram: a graph of the server, or one of the editor, where a `part` is one node. */
export type DiagramNodeInput = Omit<GraphNode, "kind"> & { kind: Kind | "module"; part?: boolean; computed?: boolean };
export type DiagramGraph = {
  nodes: DiagramNodeInput[];
  edges: GraphEdge[];
  loops: GraphLoop[];
  /** Draw both clouds of flows that touch no stock, so that the editor can connect them. */
  openFlows?: boolean;
};
export type PlacedNode = Point & { id: string; kind: NodeKind; label: string; width: number; height: number };
export type Pipe = { id: string; flow: string; end: string; direction: "in" | "out" };
export type DiagramLayout = { nodes: PlacedNode[]; pipes: Pipe[] };

const COLUMN = 170;
const CLOUD_REACH = 112;
const LANE = 130;
const BAND_GAP = 150;
/** Space above a block, which also holds the variables that later settle below the chains. */
const BLOCK_GAP = 250;
const LINK_LENGTH = 105;
const REPULSION_RANGE = 230;
/** Cells of the block in which the outputs of a population or process are arranged. */
const CELL = { x: 136, y: 78 };
const PART_SIZE = { width: 148, height: 64 };
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

export function nodeSize(kind: NodeKind, label: string): { width: number; height: number } {
  if (kind === "stock") return { width: 128, height: 62 };
  if (kind === "cloud") return { width: 40, height: 28 };
  if (kind === "module") return PART_SIZE;
  // Label below the glyph, wrapped by CSS at about 18 characters.
  const lines = Math.min(3, Math.ceil(label.length / 18));
  const width = Math.min(116, Math.max(34, Math.min(label.length, 18) * 6.4 + 8));
  // A flow's box is symmetric around the valve, so that its pipe runs through the symbol.
  return { width, height: kind === "flow" ? 28 + lines * 28 : 24 + lines * 14 };
}

/**
 * Pipes run between a flow and what it fills or drains. A flow that has only one end gets a
 * cloud, the usual symbol for material that leaves or enters the model's boundary.
 */
export function findPipes(graph: DiagramGraph): { pipes: Pipe[]; clouds: string[] } {
  const kinds = new Map(graph.nodes.map((node) => [node.id, node.kind]));
  const pipes: Pipe[] = [];
  const ends = new Map<string, Set<Pipe["direction"]>>();
  for (const edge of graph.edges) {
    if (edge.type !== "flow") continue;
    const inflow = kinds.get(edge.source) === "flow";
    const flow = inflow ? edge.source : edge.target;
    const end = inflow ? edge.target : edge.source;
    const direction = inflow ? "in" : "out";
    pipes.push({ id: `${edge.source}>${edge.target}`, flow, end, direction });
    ends.set(flow, (ends.get(flow) ?? new Set()).add(direction));
  }
  if (graph.openFlows) {
    for (const node of graph.nodes) if (node.kind === "flow" && !ends.has(node.id)) ends.set(node.id, new Set());
  }
  const clouds: string[] = [];
  for (const [flow, directions] of ends) {
    for (const direction of ["in", "out"] as const) {
      if (directions.has(direction)) continue;
      const cloud = `cloud:${direction}:${flow}`;
      clouds.push(cloud);
      pipes.push({ id: `${flow}~${cloud}`, flow, end: cloud, direction });
    }
  }
  return { pipes, clouds };
}

/**
 * Positions (centres) for every node: positions from the model are kept, material chains are
 * laid out left to right, and the remaining variables settle near what they influence.
 * Deterministic: the same graph always gives the same picture.
 */
export function layoutGraph(graph: DiagramGraph, groups: readonly { members: readonly string[] }[] = []): DiagramLayout {
  const { pipes, clouds } = findPipes(graph);
  const nodes = new Map<string, PlacedNode>();
  for (const node of graph.nodes) nodes.set(node.id, place(node));
  for (const id of clouds) {
    nodes.set(id, { id, kind: "cloud", label: "", x: 0, y: 0, ...nodeSize("cloud", "") });
  }

  const pinned = new Set<string>();
  for (const node of graph.nodes) if (node.x !== null && node.y !== null) pinned.add(node.id);

  placeChains(graph, pipes, nodes, pinned);
  const blocks = placeBlocks(graph, groups, nodes, pinned);
  placeSatellites(graph, pipes, nodes, pinned, blocks);
  return { nodes: [...nodes.values()], pipes };
}

function place(node: DiagramNodeInput): PlacedNode {
  return {
    id: node.id,
    kind: node.kind,
    label: node.label,
    x: node.x ?? 0,
    y: node.y ?? 0,
    ...(node.part ? PART_SIZE : nodeSize(node.kind, node.label)),
  };
}

type Nodes = Map<string, PlacedNode>;

/** Positions of a compact block of nodes around a centre, in reading order. */
export function blockAround(ids: readonly string[], centre: Point): Map<string, Point> {
  const columns = Math.max(1, Math.ceil(Math.sqrt(ids.length * 0.8)));
  const rows = Math.ceil(ids.length / columns);
  return new Map(
    ids.map((id, index) => [
      id,
      {
        x: centre.x + ((index % columns) - (columns - 1) / 2) * CELL.x,
        y: centre.y + (Math.floor(index / columns) - (rows - 1) / 2) * CELL.y,
      },
    ]),
  );
}

/**
 * What a population or process reports has no order of its own: one block for each part.
 * Returns the areas of the blocks, which other variables stay out of.
 */
function placeBlocks(
  graph: DiagramGraph,
  groups: readonly { members: readonly string[] }[],
  nodes: Nodes,
  pinned: Set<string>,
): PlacedNode[] {
  const areas: PlacedNode[] = [];
  const blocks = new Map<unknown, string[]>();
  for (const node of graph.nodes) {
    if ((node.kind !== "agent" && node.kind !== "process") || node.part || pinned.has(node.id)) continue;
    const key = groups.find((group) => group.members.includes(node.id)) ?? node.kind;
    blocks.set(key, [...(blocks.get(key) ?? []), node.id]);
  }
  for (const ids of blocks.values()) {
    const fixed = [...pinned].map((id) => nodes.get(id)!);
    const left = fixed.length > 0 ? Math.min(...fixed.map((node) => node.x)) : 0;
    const top = fixed.length > 0 ? Math.max(...fixed.map((node) => node.y)) + BLOCK_GAP : 0;
    const places = blockAround(ids, { x: 0, y: 0 });
    const corner = places.get(ids[0]!)!;
    for (const [id, place] of places) {
      Object.assign(nodes.get(id)!, { x: left + place.x - corner.x, y: top + place.y - corner.y });
      pinned.add(id);
    }
    const xs = ids.map((id) => nodes.get(id)!.x);
    const ys = ids.map((id) => nodes.get(id)!.y);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const size = { width: x1 - x0 + CELL.x, height: y1 - y0 + CELL.y + 20 };
    areas.push({ id: `block:${ids[0]}`, kind: "module", label: "", x: (x0 + x1) / 2, y: (y0 + y1) / 2, ...size });
  }
  return areas;
}

function placeChains(graph: DiagramGraph, pipes: Pipe[], nodes: Nodes, pinned: Set<string>): void {
  const next = new Map<string, string[]>();
  const all = new Set<string>();
  const link = (from: string, to: string) => {
    next.set(from, [...(next.get(from) ?? []), to]);
    all.add(from).add(to);
  };
  for (const pipe of pipes) {
    if (pipe.direction === "in") link(pipe.flow, pipe.end);
    else link(pipe.end, pipe.flow);
  }
  for (const node of graph.nodes) if (node.kind === "stock" || node.kind === "flow") all.add(node.id);

  const hasFixed = pinned.size > 0;
  let bottom = 0;
  if (hasFixed) {
    bottom = Math.max(...[...pinned].map((id) => nodes.get(id)!.y)) + BAND_GAP;
  }
  for (const component of components(all, next)) {
    if (component.some((id) => pinned.has(id))) {
      settleAroundPinned(component, next, pipes, nodes, pinned);
      continue;
    }
    const ranks = rankNodes(component, next);
    const columns = new Map<number, string[]>();
    for (const id of component) {
      const rank = ranks.get(id)!;
      columns.set(rank, [...(columns.get(rank) ?? []), id]);
    }
    const lanes = orderLanes(columns, next);
    const tallest = Math.max(...[...columns.values()].map((column) => column.length));
    const middle = bottom + ((tallest - 1) * LANE) / 2;
    for (const [rank, column] of columns) {
      column.forEach((id) => {
        const node = nodes.get(id)!;
        node.x = rank * COLUMN;
        node.y = middle + (lanes.get(id)! - (column.length - 1) / 2) * LANE;
        pinned.add(id);
      });
    }
    for (const id of component) {
      if (!id.startsWith("cloud:")) continue;
      // A cloud has a single flow; it sits closer to it than a stock would.
      const [target] = next.get(id) ?? [];
      const flow = target ?? component.find((other) => next.get(other)?.includes(id))!;
      nodes.get(id)!.x = nodes.get(flow)!.x + (target ? -CLOUD_REACH : CLOUD_REACH);
    }
    bottom += (tallest - 1) * LANE + LANE + BAND_GAP;
  }
}

/** Chains where the author placed some nodes: clouds and flows go beside their neighbours. */
function settleAroundPinned(
  component: string[],
  next: Map<string, string[]>,
  pipes: Pipe[],
  nodes: Nodes,
  pinned: Set<string>,
): void {
  const isCloud = (id: string) => id.startsWith("cloud:");
  const waiting = component.filter((id) => !pinned.has(id));
  waiting.sort((a, b) => Number(isCloud(a)) - Number(isCloud(b)));
  for (let pass = 0; pass <= waiting.length && waiting.some((id) => !pinned.has(id)); pass += 1) {
    for (const id of waiting) {
      if (pinned.has(id)) continue;
      const node = nodes.get(id)!;
      const after = (next.get(id) ?? []).filter((other) => pinned.has(other));
      const before = component.filter((other) => pinned.has(other) && next.get(other)?.includes(id));
      if (after.length + before.length === 0) continue;
      if (isCloud(id)) {
        const flow = nodes.get((after[0] ?? before[0])!)!;
        const pipe = pipes.find((item) => item.flow === flow.id && !isCloud(item.end));
        const stock = pipe ? nodes.get(pipe.end)! : null;
        Object.assign(node, beyond(flow, stock, before.length > 0 ? 1 : -1));
      } else {
        const known = [...after, ...before].map((other) => nodes.get(other)!);
        node.x = mean(known.map((other) => other.x));
        node.y = mean(known.map((other) => other.y));
        if (known.length === 1) node.x += (after.length > 0 ? -1 : 1) * COLUMN;
      }
      pinned.add(id);
    }
  }
}

/** The point on the far side of a flow, seen from its stock, along the dominant axis. */
function beyond(flow: Point, stock: Point | null, fallback: 1 | -1): Point {
  const reach = CLOUD_REACH;
  if (!stock) return { x: flow.x + fallback * reach, y: flow.y };
  const dx = flow.x - stock.x;
  const dy = flow.y - stock.y;
  if (Math.abs(dx) >= Math.abs(dy)) return { x: flow.x + (Math.sign(dx) || fallback) * reach, y: flow.y };
  return { x: flow.x, y: flow.y + Math.sign(dy) * reach };
}

function components(all: Set<string>, next: Map<string, string[]>): string[][] {
  const neighbours = new Map<string, string[]>([...all].map((id) => [id, []]));
  for (const [from, targets] of next) {
    for (const to of targets) {
      neighbours.get(from)!.push(to);
      neighbours.get(to)!.push(from);
    }
  }
  const seen = new Set<string>();
  const found: string[][] = [];
  for (const id of all) {
    if (seen.has(id)) continue;
    const stack = [id];
    const component: string[] = [];
    seen.add(id);
    while (stack.length > 0) {
      const current = stack.pop()!;
      component.push(current);
      for (const other of neighbours.get(current)!) {
        if (seen.has(other)) continue;
        seen.add(other);
        stack.push(other);
      }
    }
    found.push(component);
  }
  return found;
}

/** Longest-path rank along the material direction, ignoring the edges that close a cycle. */
function rankNodes(component: string[], next: Map<string, string[]>): Map<string, number> {
  const state = new Map<string, "open" | "done">();
  const order: string[] = [];
  const closing = new Set<string>();
  const visit = (id: string) => {
    state.set(id, "open");
    for (const to of next.get(id) ?? []) {
      if (state.get(to) === "open") closing.add(`${id}>${to}`);
      else if (!state.has(to)) visit(to);
    }
    state.set(id, "done");
    order.push(id);
  };
  const targets = new Set(component.flatMap((id) => next.get(id) ?? []));
  const sources = component.filter((id) => !targets.has(id));
  for (const id of [...sources, ...component]) if (!state.has(id)) visit(id);

  const ranks = new Map(component.map((id) => [id, 0]));
  const ordered = order.reverse();
  for (const id of ordered) {
    for (const to of next.get(id) ?? []) {
      if (closing.has(`${id}>${to}`)) continue;
      ranks.set(to, Math.max(ranks.get(to)!, ranks.get(id)! + 1));
    }
  }
  // Pull sources next to what they feed, so that a pipe is never longer than needed.
  for (const id of ordered.toReversed()) {
    const ahead = (next.get(id) ?? []).filter((to) => !closing.has(`${id}>${to}`));
    if (ahead.length > 0 && !targets.has(id)) {
      ranks.set(id, Math.min(...ahead.map((to) => ranks.get(to)!)) - 1);
    }
  }
  return ranks;
}

/** A few barycentre sweeps to reduce crossings between neighbouring columns. */
function orderLanes(columns: Map<number, string[]>, next: Map<string, string[]>): Map<string, number> {
  const lanes = new Map<string, number>();
  for (const column of columns.values()) column.forEach((id, lane) => lanes.set(id, lane));
  const neighbours = new Map<string, string[]>();
  for (const [from, targets] of next) {
    for (const to of targets) {
      neighbours.set(from, [...(neighbours.get(from) ?? []), to]);
      neighbours.set(to, [...(neighbours.get(to) ?? []), from]);
    }
  }
  const centred = (id: string) => {
    const column = [...columns.values()].find((ids) => ids.includes(id))!;
    return lanes.get(id)! - (column.length - 1) / 2;
  };
  for (let sweep = 0; sweep < 6; sweep += 1) {
    for (const column of columns.values()) {
      const weight = new Map(
        column.map((id) => [id, mean((neighbours.get(id) ?? [id]).filter((n) => lanes.has(n)).map(centred))]),
      );
      column.sort((a, b) => weight.get(a)! - weight.get(b)! || lanes.get(a)! - lanes.get(b)!);
      column.forEach((id, lane) => lanes.set(id, lane));
    }
  }
  return lanes;
}

/** Everything that is not part of a chain: a small force simulation around the pinned nodes. */
function placeSatellites(
  graph: DiagramGraph,
  pipes: Pipe[],
  nodes: Nodes,
  pinned: Set<string>,
  blocks: readonly PlacedNode[],
): void {
  const free = graph.nodes.filter((node) => !pinned.has(node.id)).map((node) => nodes.get(node.id)!);
  if (free.length === 0) return;
  const links = graph.edges
    .filter((edge) => edge.type === "influence" && nodes.has(edge.source) && nodes.has(edge.target))
    .map((edge) => [nodes.get(edge.source)!, nodes.get(edge.target)!] as const);

  // Start next to an already placed neighbour, working outwards.
  const settled = new Set(pinned);
  const pending = [...free];
  let turn = 0;
  while (pending.length > 0) {
    let index = pending.findIndex((node) => anchorsOf(node, links, settled).length > 0);
    if (index === -1) index = 0;
    const [node] = pending.splice(index, 1);
    const anchors = anchorsOf(node!, links, settled);
    const angle = turn * GOLDEN_ANGLE - Math.PI / 2;
    const radius = anchors.length === 1 ? LINK_LENGTH : LINK_LENGTH * 0.6;
    node!.x = mean(anchors.map((other) => other.x)) + Math.cos(angle) * radius;
    node!.y = mean(anchors.map((other) => other.y)) + Math.sin(angle) * radius;
    settled.add(node!.id);
    turn += 1;
  }

  const obstacles: PlacedNode[] = [...blocks, ...[...nodes.values()].filter((node) => pinned.has(node.id))];
  for (const pipe of pipes) {
    const flow = nodes.get(pipe.flow)!;
    const route = routePipe(flow, nodes.get(pipe.end)!);
    const stops = [...route.slice(1, -1), ...route.slice(1).map((point, index) => midpoint(route[index]!, point))];
    stops.forEach((stop, index) => {
      obstacles.push({ ...flow, ...stop, id: `${pipe.id}:${index}`, width: 40, height: 26 });
    });
  }

  const steps = 260;
  for (let step = 0; step < steps; step += 1) {
    const heat = 1 - step / steps;
    for (const [from, to] of links) {
      const dx = to.x - from.x;
      const dy = to.y - from.y;
      const distance = Math.hypot(dx, dy) || 1;
      const pull = ((distance - LINK_LENGTH) / distance) * 0.06 * heat;
      if (!pinned.has(from.id)) shift(from, dx * pull, dy * pull);
      if (!pinned.has(to.id)) shift(to, -dx * pull, -dy * pull);
    }
    for (let i = 0; i < free.length; i += 1) {
      const node = free[i]!;
      for (const other of obstacles) separate(node, other, 1);
      for (let j = i + 1; j < free.length; j += 1) {
        separate(node, free[j]!, 0.5);
        separate(free[j]!, node, 0.5);
        repel(node, free[j]!, heat);
      }
    }
  }
}

function anchorsOf(node: PlacedNode, links: readonly (readonly [PlacedNode, PlacedNode])[], settled: Set<string>) {
  const anchors: PlacedNode[] = [];
  for (const [from, to] of links) {
    if (from === node && to !== node && settled.has(to.id)) anchors.push(to);
    if (to === node && from !== node && settled.has(from.id)) anchors.push(from);
  }
  return anchors;
}

/** Moves `node` out of the padded box of `other` along the cheaper axis. */
function separate(node: PlacedNode, other: PlacedNode, share: number): void {
  const padX = 26;
  const padY = 20;
  const dx = node.x - other.x;
  const dy = node.y - other.y;
  const overlapX = (node.width + other.width) / 2 + padX - Math.abs(dx);
  const overlapY = (node.height + other.height) / 2 + padY - Math.abs(dy);
  if (overlapX <= 0 || overlapY <= 0) return;
  if (overlapX < overlapY) shift(node, (dx < 0 ? -1 : 1) * overlapX * share, 0);
  else shift(node, 0, (dy < 0 ? -1 : 1) * overlapY * share);
}

/** Gentle push between nearby satellites, which spreads clusters before boxes even touch. */
function repel(a: PlacedNode, b: PlacedNode, heat: number): void {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const distance = Math.hypot(dx, dy) || 1;
  if (distance > REPULSION_RANGE) return;
  const push = ((1 - distance / REPULSION_RANGE) * 5 * heat) / distance;
  shift(a, -dx * push, -dy * push);
  shift(b, dx * push, dy * push);
}

function midpoint(a: Point, b: Point): Point {
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
}

function shift(node: PlacedNode, dx: number, dy: number): void {
  node.x += dx;
  node.y += dy;
}

function mean(values: number[]): number {
  return values.length === 0 ? 0 : values.reduce((sum, value) => sum + value, 0) / values.length;
}

export type Box = Point & { width: number; height: number };

/** The node under a point, or the nearest within a tolerance that suits a finger. */
export function nodeAt<T extends Box>(nodes: readonly T[], point: Point, margin = 10): T | null {
  let best: T | null = null;
  let nearest = Infinity;
  for (const node of nodes) {
    const dx = Math.abs(node.x - point.x);
    const dy = Math.abs(node.y - point.y);
    if (dx > node.width / 2 + margin || dy > node.height / 2 + margin) continue;
    const distance = Math.hypot(dx, dy);
    if (distance < nearest) [best, nearest] = [node, distance];
  }
  return best;
}

/** Where the segment from the box centre towards `to` leaves the box, plus a small margin. */
export function clipToBox(box: Box, to: Point, margin = 4): Point {
  const dx = to.x - box.x;
  const dy = to.y - box.y;
  if (dx === 0 && dy === 0) return { x: box.x, y: box.y };
  const scaleX = dx === 0 ? Infinity : (box.width / 2 + margin) / Math.abs(dx);
  const scaleY = dy === 0 ? Infinity : (box.height / 2 + margin) / Math.abs(dy);
  const scale = Math.min(scaleX, scaleY, 1);
  return { x: box.x + dx * scale, y: box.y + dy * scale };
}

/** A pipe from the valve centre to the edge of a box: straight if possible, else one elbow. */
export function routePipe(valve: Point, box: Box): Point[] {
  const { x, y, width, height } = box;
  const dx = valve.x - x;
  const dy = valve.y - y;
  if (Math.abs(dy) < height / 2 - 6) return [valve, { x: x + Math.sign(dx) * (width / 2), y: valve.y }];
  if (Math.abs(dx) < width / 2 - 6) return [valve, { x: valve.x, y: y + Math.sign(dy) * (height / 2) }];
  return [valve, { x, y: valve.y }, { x, y: y + Math.sign(dy) * (height / 2) }];
}

/** SVG path through the points with rounded corners. */
export function roundedPath(points: readonly Point[], radius = 14): string {
  const [first, ...rest] = points;
  if (!first) return "";
  let path = `M${first.x},${first.y}`;
  rest.forEach((point, index) => {
    const previous = points[index]!;
    const following = rest[index + 1];
    if (!following) {
      path += `L${point.x},${point.y}`;
      return;
    }
    const before = toward(point, previous, radius);
    const after = toward(point, following, radius);
    path += `L${before.x},${before.y}Q${point.x},${point.y} ${after.x},${after.y}`;
  });
  return path;
}

function toward(from: Point, to: Point, distance: number): Point {
  const length = Math.hypot(to.x - from.x, to.y - from.y) || 1;
  const reach = Math.min(distance, length / 2) / length;
  return { x: from.x + (to.x - from.x) * reach, y: from.y + (to.y - from.y) * reach };
}

/** A slightly bowed influence link between two boxes, with a place for its polarity sign. */
export function influenceCurve(from: Box, to: Box): { path: string; sign: Point } {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy) || 1;
  const bow = Math.min(34, length * 0.16);
  const control = { x: (from.x + to.x) / 2 - (dy / length) * bow, y: (from.y + to.y) / 2 + (dx / length) * bow };
  const start = clipToBox(from, control, 3);
  const end = clipToBox(to, control, 5);
  const t = 0.8;
  const onCurve = {
    x: (1 - t) ** 2 * start.x + 2 * (1 - t) * t * control.x + t ** 2 * end.x,
    y: (1 - t) ** 2 * start.y + 2 * (1 - t) * t * control.y + t ** 2 * end.y,
  };
  return {
    path: `M${start.x},${start.y}Q${control.x},${control.y} ${end.x},${end.y}`,
    sign: { x: onCurve.x - (dy / length) * 9, y: onCurve.y + (dx / length) * 9 },
  };
}

/** Edge ids (`source>target`) that a feedback loop runs along. */
export function loopEdges(loop: readonly string[], graph: DiagramGraph): Set<string> {
  const steps = new Set(loop.map((id, index) => `${id}>${loop[(index + 1) % loop.length]}`));
  const found = new Set<string>();
  for (const edge of graph.edges) {
    const id = `${edge.source}>${edge.target}`;
    // An outflow is drawn stock -> flow while it acts on the stock in the other direction.
    if (steps.has(id) || (edge.type === "flow" && steps.has(`${edge.target}>${edge.source}`))) found.add(id);
  }
  return found;
}
