"use client";

import { Background, Controls, ReactFlow, useNodesState } from "@xyflow/react";
import { useMemo } from "react";
import type { Graph } from "@/lib/api";
import { loopEdges } from "@/lib/layout";
import { AnimatorContext, type DiagramAnimator } from "./animator";
import { buildDiagram, type DiagramGroup } from "./build";
import { ArrowMarkers, edgeTypes, type DiagramEdge } from "./edges";
import { GroupFrames } from "./group-frames";
import { nodeTypes } from "./nodes";

type DiagramProps = {
  graph: Graph;
  groups?: readonly DiagramGroup[];
  /** Node ids of the feedback loop to emphasise. */
  loop?: readonly string[] | null;
  /** Keeps the rest of the diagram readable, for an emphasis that changes during playback. */
  gentle?: boolean;
  selected?: string | null;
  onSelect?: (id: string | null) => void;
  animator?: DiagramAnimator | null;
  /** Variables that have results; others stay without a level or number. */
  seriesIds?: ReadonlySet<string>;
  /** The diagram is one part of a page to read, so the wheel scrolls that page. */
  embedded?: boolean;
  label: string;
};

function findEmphasis(graph: Graph, loop: readonly string[] | null, selected: string | null) {
  if (loop) return { nodes: new Set(loop), edges: loopEdges(loop, graph) };
  if (!selected) return null;
  const touching = graph.edges.filter((edge) => edge.source === selected || edge.target === selected);
  return {
    nodes: new Set([selected, ...touching.flatMap((edge) => [edge.source, edge.target])]),
    edges: new Set(touching.map((edge) => `${edge.source}>${edge.target}`)),
  };
}

const NO_GROUPS: readonly DiagramGroup[] = [];

export function Diagram({
  graph,
  groups = NO_GROUPS,
  loop = null,
  gentle = false,
  selected = null,
  onSelect,
  animator = null,
  seriesIds,
  embedded = animator !== null,
  label,
}: DiagramProps) {
  const built = useMemo(() => buildDiagram(graph, groups), [graph, groups]);
  const dim = gentle ? "is-quiet" : "is-dimmed";
  const [nodes, , onNodesChange] = useNodesState(built.nodes);
  const emphasis = useMemo(() => findEmphasis(graph, loop, selected), [graph, loop, selected]);

  const shownNodes = useMemo(
    () =>
      nodes.map((node) => ({
        ...node,
        selected: node.id === selected,
        className: emphasis && !emphasis.nodes.has(node.id) ? dim : "",
        data: { ...node.data, hasSeries: seriesIds?.has(node.id) ?? false },
      })),
    [nodes, emphasis, selected, seriesIds, dim],
  );
  const shownEdges = useMemo(
    () =>
      built.edges.map((edge) => {
        // A pipe is stored valve first, while graph edges follow the material.
        const lit =
          emphasis !== null &&
          (emphasis.edges.has(`${edge.source}>${edge.target}`) ||
            (edge.type === "pipe" && emphasis.edges.has(`${edge.target}>${edge.source}`)));
        const className = emphasis && !lit ? dim : "";
        return { ...edge, className, data: { ...edge.data, lit } } as DiagramEdge;
      }),
    [built.edges, emphasis, dim],
  );

  return (
    <div className="diagram relative size-full" role="group" aria-label={label}>
      <ArrowMarkers />
      <AnimatorContext value={animator}>
        <ReactFlow
          nodes={shownNodes}
          edges={shownEdges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onNodesChange={onNodesChange}
          onNodeClick={(_, node) => onSelect?.(node.id === selected ? null : node.id)}
          onPaneClick={() => onSelect?.(null)}
          nodeOrigin={[0.5, 0.5]}
          nodesConnectable={false}
          edgesFocusable={false}
          elementsSelectable
          deleteKeyCode={null}
          // On a results page the wheel keeps scrolling the page; pinch or Ctrl+wheel zooms.
          zoomOnScroll={!embedded}
          preventScrolling={!embedded}
          fitView
          fitViewOptions={{ padding: "32px", maxZoom: 1.25 }}
          minZoom={0.15}
          maxZoom={2.5}
        >
          <GroupFrames groups={groups} nodes={nodes} />
          <Background gap={24} size={1.2} color="var(--line)" />
          <Controls showInteractive={false} position="bottom-right" />
        </ReactFlow>
      </AnimatorContext>
    </div>
  );
}
