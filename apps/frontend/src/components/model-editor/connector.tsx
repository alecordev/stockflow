"use client";

import { useReactFlow, ViewportPortal } from "@xyflow/react";
import { useCallback, useEffect, useRef, useState } from "react";
import { clipToBox, nodeAt, type Point } from "@/lib/layout";
import type { End } from "@/lib/model-edit";
import type { DiagramNode } from "../diagram/nodes";

type Drag = { from: End; to: End; tool: "flow" | "link" };

/** Reads the pointer in the coordinates of the diagram, with the node under it. */
export function useEndAt() {
  const flow = useReactFlow<DiagramNode>();
  return useCallback(
    (event: { clientX: number; clientY: number }): End => {
      const at = flow.screenToFlowPosition({ x: event.clientX, y: event.clientY });
      const boxes = flow.getNodes().map((node) => ({ id: node.id, ...node.position, width: node.data.width, height: node.data.height }));
      const node = nodeAt(boxes, at);
      return node ? { id: node.id, at: { x: node.x, y: node.y } } : { id: null, at };
    },
    [flow],
  );
}

/**
 * Drags a new connection with the pointer. The same gesture serves the flow and influence tools and
 * the handle beside a selected node, with mouse, pen and finger.
 */
export function useConnector(onConnect: (from: End, to: End, tool: Drag["tool"]) => void) {
  const endAt = useEndAt();
  const [drag, setDrag] = useState<Drag | null>(null);
  const finish = useRef<((event: PointerEvent | null) => void) | null>(null);

  const start = useCallback(
    (event: React.PointerEvent, tool: Drag["tool"], source?: End) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const from = source ?? endAt(event);
      const move = (next: PointerEvent) => setDrag({ from, to: endAt(next), tool });
      const stop = (next: PointerEvent | null) => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", stop);
        window.removeEventListener("pointercancel", cancel);
        window.removeEventListener("keydown", onKey, true);
        finish.current = null;
        setDrag(null);
        if (!next) return;
        const to = endAt(next);
        // A press without movement is not a connection.
        if (Math.hypot(to.at.x - from.at.x, to.at.y - from.at.y) > 24) onConnect(from, to, tool);
      };
      const cancel = () => stop(null);
      const onKey = (key: KeyboardEvent) => {
        if (key.key !== "Escape") return;
        key.stopPropagation();
        cancel();
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", stop);
      window.addEventListener("pointercancel", cancel);
      window.addEventListener("keydown", onKey, true);
      finish.current = stop;
      setDrag({ from, to: from, tool });
    },
    [endAt, onConnect],
  );
  useEffect(() => () => finish.current?.(null), []);
  return { drag, start };
}

/** The connection while it is being dragged. */
export function DragLine({ drag }: { drag: Drag | null }) {
  const flow = useReactFlow<DiagramNode>();
  if (!drag) return null;
  const boxOf = (id: string | null) => {
    const node = id === null ? undefined : flow.getNode(id);
    return node && { ...node.position, width: node.data.width, height: node.data.height };
  };
  const [from, to] = [boxOf(drag.from.id), boxOf(drag.to.id)];
  const start: Point = from ? clipToBox(from, drag.to.at) : drag.from.at;
  const end: Point = to ? clipToBox(to, drag.from.at) : drag.to.at;
  return (
    <ViewportPortal>
      <svg aria-hidden className="pointer-events-none absolute top-0 left-0 z-50 size-px overflow-visible">
        {to && (
          <rect
            x={to.x - to.width / 2 - 6}
            y={to.y - to.height / 2 - 6}
            width={to.width + 12}
            height={to.height + 12}
            rx={8}
            fill="none"
            stroke="var(--dye)"
            strokeWidth={2}
            strokeDasharray="5 4"
          />
        )}
        <line
          x1={start.x}
          y1={start.y}
          x2={end.x}
          y2={end.y}
          stroke="var(--dye)"
          strokeWidth={drag.tool === "flow" ? 7 : 2}
          strokeLinecap="round"
          opacity={0.85}
        />
        <circle cx={end.x} cy={end.y} r={6} fill="var(--dye)" />
      </svg>
    </ViewportPortal>
  );
}
