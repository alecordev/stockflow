import { describe, expect, it } from "vitest";
import type { Graph, GraphNode, Kind } from "@/lib/api";
import { clipToBox, findPipes, layoutGraph, loopEdges, nodeAt, roundedPath, routePipe, type PlacedNode } from "@/lib/layout";

const node = (id: string, kind: Kind, x: number | null = null, y: number | null = null): GraphNode => ({
  id, kind, x, y, label: id, unit: "", doc: "", equation: "",
});

function chain(): Graph {
  return {
    nodes: [
      node("stock", "stock"),
      node("in", "flow"),
      node("out", "flow"),
      node("next", "stock"),
      ...["a", "b", "c", "d", "e", "f"].map((id) => node(id, "constant")),
    ],
    edges: [
      { source: "in", target: "stock", type: "flow", polarity: "+" },
      { source: "stock", target: "out", type: "flow", polarity: "-" },
      { source: "out", target: "next", type: "flow", polarity: "+" },
      ...["a", "b", "c", "d"].map((id) => ({ source: id, target: "in", type: "influence", polarity: "+" }) as const),
      { source: "e", target: "out", type: "influence", polarity: "-" },
      { source: "stock", target: "out", type: "influence", polarity: "+" },
    ],
    loops: [],
  };
}
const byId = (nodes: PlacedNode[]) => new Map(nodes.map((item) => [item.id, item]));
const overlap = (a: PlacedNode, b: PlacedNode) =>
  Math.abs(a.x - b.x) < (a.width + b.width) / 2 && Math.abs(a.y - b.y) < (a.height + b.height) / 2;

describe("findPipes", () => {
  it("adds a cloud only where a flow has no stock", () => {
    const { pipes, clouds } = findPipes(chain());
    expect(clouds).toEqual(["cloud:out:in"]);
    expect(pipes).toContainEqual({ id: "stock>out", flow: "out", end: "stock", direction: "out" });
    expect(pipes).toHaveLength(4);
  });
});

describe("layoutGraph", () => {
  it("runs a material chain from left to right on one line", () => {
    const placed = byId(layoutGraph(chain()).nodes);
    const order = ["cloud:out:in", "in", "stock", "out", "next"].map((id) => placed.get(id)!);
    expect(order.map((item) => item.x)).toEqual(order.map((item) => item.x).toSorted((a, b) => a - b));
    expect(new Set(order.map((item) => item.y)).size).toBe(1);
  });

  it("keeps symbols apart and is deterministic", () => {
    const { nodes } = layoutGraph(chain());
    for (const [index, a] of nodes.entries()) {
      expect(Number.isFinite(a.x) && Number.isFinite(a.y)).toBe(true);
      for (const b of nodes.slice(index + 1)) expect(overlap(a, b), `${a.id} over ${b.id}`).toBe(false);
    }
    expect(layoutGraph(chain()).nodes).toEqual(nodes);
  });

  it("keeps the positions given by the model and places the rest around them", () => {
    const graph = chain();
    graph.nodes[0] = node("stock", "stock", 500, 300);
    const placed = byId(layoutGraph(graph).nodes);
    expect(placed.get("stock")).toMatchObject({ x: 500, y: 300 });
    expect(placed.get("in")!.x).toBeLessThan(500);
    expect(placed.get("out")!.x).toBeGreaterThan(500);
  });

  it("accepts a cycle of stocks and an empty graph", () => {
    const cycle: Graph = {
      nodes: [node("a", "stock"), node("b", "stock"), node("ab", "flow"), node("ba", "flow")],
      edges: [
        { source: "a", target: "ab", type: "flow", polarity: "-" },
        { source: "ab", target: "b", type: "flow", polarity: "+" },
        { source: "b", target: "ba", type: "flow", polarity: "-" },
        { source: "ba", target: "a", type: "flow", polarity: "+" },
      ],
      loops: [],
    };
    const positions = layoutGraph(cycle).nodes.map(({ x, y }) => `${x},${y}`);
    expect(new Set(positions).size).toBe(4);
    expect(layoutGraph({ nodes: [], edges: [], loops: [] })).toEqual({ nodes: [], pipes: [] });
  });
});

describe("edge geometry", () => {
  const box = { x: 100, y: 100, width: 80, height: 40 };

  it("ends links at the border of the box", () => {
    expect(clipToBox(box, { x: 300, y: 100 }, 0)).toEqual({ x: 140, y: 100 });
    expect(clipToBox(box, { x: 100, y: 0 }, 0)).toEqual({ x: 100, y: 80 });
  });

  it("routes pipes straight when possible and with one elbow otherwise", () => {
    expect(routePipe({ x: 0, y: 105 }, box)).toEqual([{ x: 0, y: 105 }, { x: 60, y: 105 }]);
    expect(routePipe({ x: 110, y: 300 }, box)).toEqual([{ x: 110, y: 300 }, { x: 110, y: 120 }]);
    expect(routePipe({ x: 0, y: 0 }, box)).toEqual([{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 80 }]);
  });

  it("rounds corners", () => {
    expect(roundedPath([{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 100 }], 10)).toBe(
      "M0,0L90,0Q100,0 100,10L100,100",
    );
  });
});

describe("loopEdges", () => {
  it("follows an outflow against its drawing direction", () => {
    const edges = loopEdges(["stock", "out"], chain());
    expect([...edges]).toEqual(["stock>out"]);
    expect([...loopEdges(["in", "stock"], chain())]).toEqual(["in>stock"]);
  });
});

describe("nodeAt", () => {
  it("finds the nearest node under a point, with some tolerance", () => {
    const boxes = [
      { id: "a", x: 0, y: 0, width: 100, height: 40 },
      { id: "b", x: 100, y: 0, width: 100, height: 40 },
    ];
    expect(nodeAt(boxes, { x: 54, y: 0 })?.id).toBe("b");
    expect(nodeAt(boxes, { x: 0, y: 26 })?.id).toBe("a");
    expect(nodeAt(boxes, { x: 0, y: 60 })).toBeNull();
  });
});

describe("outputs of agents and processes", () => {
  it("are arranged as one block for each part, below the chains", () => {
    const outputs = ["p_a", "p_b", "p_c", "p_d"].map((id) => node(id, "agent"));
    const graph = { ...chain(), nodes: [...chain().nodes, ...outputs] };
    const placed = byId(layoutGraph(graph, [{ members: outputs.map((item) => item.id) }]).nodes);
    const block = outputs.map((item) => placed.get(item.id)!);
    expect(Math.min(...block.map((item) => item.y))).toBeGreaterThan(placed.get("stock")!.y);
    expect(Math.max(...block.map((item) => item.x)) - Math.min(...block.map((item) => item.x))).toBeLessThan(300);
    expect(new Set(block.map((item) => `${item.x},${item.y}`)).size).toBe(4);
  });

  it("keep other variables out of their block", () => {
    const outputs = Array.from({ length: 9 }, (_, index) => node(`p_${index}`, "agent"));
    const graph: Graph = {
      nodes: [...chain().nodes, ...outputs, node("load", "auxiliary")],
      edges: [...chain().edges, ...outputs.map((item) => ({ source: item.id, target: "load", type: "influence", polarity: "+" }) as const)],
      loops: [],
    };
    const placed = byId(layoutGraph(graph, [{ members: outputs.map((item) => item.id) }]).nodes);
    const block = outputs.map((item) => placed.get(item.id)!);
    const load = placed.get("load")!;
    const within = (axis: "x" | "y") =>
      load[axis] > Math.min(...block.map((item) => item[axis])) && load[axis] < Math.max(...block.map((item) => item[axis]));
    expect(within("x") && within("y")).toBe(false);
  });
});
