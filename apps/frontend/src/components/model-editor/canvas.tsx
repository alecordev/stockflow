"use client";

import { Background, Controls, NodeToolbar, Position, ReactFlow, ReactFlowProvider, useReactFlow, type NodeChangeset } from "@xyflow/react";
import { Spline, Trash2 } from "lucide-react";
import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import type { DiagramGraph, Point } from "@/lib/layout";
import type { End, Link, NewKind } from "@/lib/model-edit";
import { buildDiagram } from "../diagram/build";
import { ArrowMarkers, edgeTypes, type DiagramEdge } from "../diagram/edges";
import { nodeTypes, type DiagramNode } from "../diagram/nodes";
import { DragLine, useConnector } from "./connector";
import { TOOLS, type Tool } from "./tools";

export type CanvasHandle = { centre: () => Point; fit: () => void };
type Props = {
  graph: DiagramGraph;
  links: readonly Link[];
  alerts: ReadonlyMap<string, "error" | "warning">;
  tool: Tool;
  selection: readonly string[];
  onSelection: (ids: string[]) => void;
  onAdd: (kind: NewKind, at: Point) => void;
  onConnect: (from: End, to: End, tool: "flow" | "link") => void;
  onMove: (places: Map<string, Point>) => void;
  onRemove: (ids: string[]) => void;
  label: string;
  ref?: React.Ref<CanvasHandle>;
};

export function EditorCanvas(props: Props) {
  return (
    <ReactFlowProvider>
      <Canvas {...props} />
    </ReactFlowProvider>
  );
}

function Canvas({ graph, links, alerts, tool, selection, onSelection, onAdd, onConnect, onMove, onRemove, label, ref }: Props) {
  const flow = useReactFlow<DiagramNode>();
  const host = useRef<HTMLDivElement>(null);
  const built = useMemo(() => buildDiagram(graph), [graph]);
  const [nodes, setNodes] = useState(built.nodes);
  const [shown, setShown] = useState(built);
  const [menu, setMenu] = useState<{ at: Point; left: number; top: number } | null>(null);
  if (shown !== built) {
    // Keep what React Flow measured, or every edit would hide the diagram for a moment.
    const measured = new Map(nodes.map((node) => [node.id, node.measured]));
    setShown(built);
    setNodes(built.nodes.map((node) => ({ ...node, measured: node.type === "stock" || node.type === "part" ? measured.get(node.id) : undefined })));
  }

  const { drag, start } = useConnector(onConnect);
  const centre = useCallback(() => {
    const box = host.current!.getBoundingClientRect();
    return flow.screenToFlowPosition({ x: box.left + box.width / 2, y: box.top + box.height / 2 });
  }, [flow]);
  useImperativeHandle(ref, () => ({ centre, fit: () => void flow.fitView({ padding: "48px", maxZoom: 1.25 }) }), [centre, flow]);

  const onNodesChange = (changes: NodeChangeset<DiagramNode>) => {
    const picked = new Set(selection);
    const places = new Map<string, Point>();
    for (const change of changes) {
      if (change.type === "select") {
        if (change.selected) picked.add(change.id);
        else picked.delete(change.id);
      }
      if (change.type === "position" && change.position && !change.dragging) places.set(change.id, change.position);
    }
    setNodes((current) => changes.applyTo(current));
    if (picked.size !== selection.length || selection.some((id) => !picked.has(id))) onSelection([...picked]);
    const moved = [...places].filter(([id, place]) => {
      const node = built.nodes.find((item) => item.id === id);
      return node && Math.hypot(node.position.x - place.x, node.position.y - place.y) > 0.5;
    });
    if (moved.length > 0) onMove(new Map(moved));
  };

  const shownNodes = useMemo<DiagramNode[]>(() => {
    const chosen = new Set(selection);
    return nodes.map((node) => ({
      ...node,
      selected: chosen.has(node.id),
      draggable: node.data.kind !== "cloud",
      data: { ...node.data, alert: alerts.get(node.id) },
    }));
  }, [nodes, selection, alerts]);
  const edges = useMemo<DiagramEdge[]>(() => {
    const placed = new Map(built.nodes.map((node) => [node.id, node.data]));
    const open = links.flatMap<DiagramEdge>(({ source, target }) => {
      const [from, to] = [placed.get(source), placed.get(target)];
      if (!from || !to) return [];
      const data = { from, to, polarity: "?" as const, lit: false, open: true };
      return [{ id: `${source}>${target}:open`, type: "influence", source, target, data }];
    });
    const lit = (edge: DiagramEdge) => selection.length === 1 && (edge.source === selection[0] || edge.target === selection[0]);
    return [...built.edges.map((edge) => ({ ...edge, data: { ...edge.data, lit: lit(edge) } }) as DiagramEdge), ...open];
  }, [built, links, selection]);

  const only = selection.length === 1 ? nodes.find((node) => node.id === selection[0]) : undefined;
  const placing = tool !== "select";
  return (
    <div
      ref={host}
      role="group"
      aria-label={label}
      className={`diagram relative size-full ${placing ? "is-placing" : ""}`}
      onDoubleClick={(event) => {
        if (!(event.target as HTMLElement).classList.contains("react-flow__pane")) return;
        const box = host.current!.getBoundingClientRect();
        const at = flow.screenToFlowPosition({ x: event.clientX, y: event.clientY });
        setMenu({ at, left: Math.min(event.clientX - box.left, box.width - 170), top: Math.min(event.clientY - box.top, box.height - 210) });
      }}
    >
      <ArrowMarkers />
      <ReactFlow
        nodes={shownNodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={onNodesChange}
        nodeOrigin={[0.5, 0.5]}
        nodesConnectable={false}
        edgesFocusable={false}
        zoomOnDoubleClick={false}
        deleteKeyCode={null}
        multiSelectionKeyCode={["Shift", "Meta", "Control"]}
        selectionKeyCode="Shift"
        nodeDragThreshold={2}
        fitView
        fitViewOptions={{ padding: "48px", maxZoom: 1.25 }}
        minZoom={0.15}
        maxZoom={2.5}
      >
        <Background gap={24} size={1.2} color="var(--line)" />
        <Controls showInteractive={false} position="bottom-right" />
        <DragLine drag={drag} />
        {only && !placing && !drag && (
          <NodeToolbar nodeId={only.id} isVisible position={Position.Top} offset={10} className="flex rounded-md border border-line-strong bg-panel p-0.5 shadow-md shadow-black/10">
            <button
              type="button"
              aria-label="Drag to another variable to connect"
              title="Drag to another variable to connect"
              className="flex size-8 cursor-grab touch-none items-center justify-center rounded-[4px] hover:bg-ink/8"
              onPointerDown={(event) => start(event, only.data.kind === "stock" ? "flow" : "link", { id: only.id, at: only.position })}
            >
              <Spline aria-hidden className="size-4" />
            </button>
            <button
              type="button"
              aria-label="Delete"
              title="Delete"
              className="flex size-8 items-center justify-center rounded-[4px] hover:bg-ink/8"
              onClick={() => onRemove([only.id])}
            >
              <Trash2 aria-hidden className="size-4" />
            </button>
          </NodeToolbar>
        )}
      </ReactFlow>
      {placing && (
        <div
          aria-hidden
          className="absolute inset-0 z-10 cursor-crosshair touch-none"
          onPointerDown={(event) => (tool === "flow" || tool === "link") && start(event, tool)}
          onClick={(event) => {
            if (tool === "flow" || tool === "link") return;
            onAdd(tool, flow.screenToFlowPosition({ x: event.clientX, y: event.clientY }));
          }}
        />
      )}
      {menu && <AddMenu {...menu} onClose={() => setMenu(null)} onAdd={(kind) => onAdd(kind, menu.at)} />}
    </div>
  );
}

const ADDABLE = TOOLS.filter((item): item is (typeof TOOLS)[number] & { tool: NewKind } => item.tool !== "select" && item.tool !== "link");

/** Opens where an empty place was double-clicked. */
function AddMenu({ left, top, onAdd, onClose }: { left: number; top: number; onAdd: (kind: NewKind) => void; onClose: () => void }) {
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    root.current?.querySelector("button")?.focus();
    const onPointer = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) onClose();
    };
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [onClose]);
  return (
    <div
      ref={root}
      role="group"
      aria-label="Add here"
      style={{ left, top }}
      className="absolute z-20 flex w-40 flex-col rounded-md border border-line-strong bg-panel p-1 shadow-lg shadow-black/15"
    >
      {ADDABLE.map(({ tool, label, icon }) => (
        <button
          key={tool}
          type="button"
          className="flex items-center gap-2 rounded-[4px] px-3 py-2 text-left text-sm hover:bg-ink/8"
          onClick={() => {
            onAdd(tool);
            onClose();
          }}
        >
          {icon} {label}
        </button>
      ))}
    </div>
  );
}
