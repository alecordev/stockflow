import { layoutGraph, routePipe, type DiagramGraph } from "@/lib/layout";
import type { DiagramEdge } from "./edges";
import { KIND_NAMES } from "./glyphs";
import type { DiagramNode } from "./nodes";

/** Variables that belong together, such as those of one module; drawn with a frame around them. */
export type DiagramGroup = { id: string; label: string; members: readonly string[] };

/** Turns a graph into nodes and edges for React Flow, with every position settled. */
export function buildDiagram(graph: DiagramGraph, groups: readonly DiagramGroup[] = []): { nodes: DiagramNode[]; edges: DiagramEdge[] } {
  const layout = layoutGraph(graph, groups);
  const parts = new Set(graph.nodes.filter((node) => node.part).map((node) => node.id));
  const placed = new Map(layout.nodes.map((node) => [node.id, node]));
  const verticals = new Map<string, boolean>();
  for (const pipe of layout.pipes) {
    const [from, to] = routePipe(placed.get(pipe.flow)!, placed.get(pipe.end)!);
    const vertical = Math.abs(to!.y - from!.y) > Math.abs(to!.x - from!.x);
    verticals.set(pipe.flow, vertical && (verticals.get(pipe.flow) ?? true));
  }
  const nodes = layout.nodes.map<DiagramNode>((node) => ({
    id: node.id,
    type: parts.has(node.id) ? "part" : node.kind === "stock" || node.kind === "cloud" ? node.kind : "symbol",
    position: { x: node.x, y: node.y },
    selectable: node.kind !== "cloud",
    focusable: node.kind !== "cloud",
    ariaLabel: node.kind === "cloud" ? "Model boundary" : `${node.label}, ${KIND_NAMES[node.kind].one.toLowerCase()}`,
    data: {
      label: node.label,
      kind: node.kind,
      width: node.width,
      height: node.height,
      vertical: verticals.get(node.id) ?? false,
      hasSeries: false,
    },
  }));
  const pipes = layout.pipes.map<DiagramEdge>((pipe) => ({
    id: pipe.id,
    type: "pipe",
    source: pipe.flow,
    target: pipe.end,
    data: { flow: pipe.flow, end: placed.get(pipe.end)!, fills: pipe.direction === "in", lit: false },
  }));
  const influences = graph.edges
    .filter((edge) => edge.type === "influence" && placed.has(edge.source) && placed.has(edge.target))
    .map<DiagramEdge>((edge) => ({
      id: `${edge.source}>${edge.target}:influence`,
      type: "influence",
      source: edge.source,
      target: edge.target,
      data: { from: placed.get(edge.source)!, to: placed.get(edge.target)!, polarity: edge.polarity, lit: false },
    }));
  return { nodes, edges: [...pipes, ...influences] };
}
