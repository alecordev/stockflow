"use client";

import type { Edge, EdgeProps } from "@xyflow/react";
import { useCallback, useContext } from "react";
import { influenceCurve, roundedPath, routePipe } from "@/lib/layout";
import { AnimatorContext } from "./animator";

type Size = { width: number; height: number };
export type PipeEdge = Edge<{ flow: string; end: Size; fills: boolean; lit: boolean }, "pipe">;
export type InfluenceEdge = Edge<{ from: Size; to: Size; polarity: "+" | "-" | "?"; lit: boolean; /** Drawn, but not in the equation yet. */ open?: boolean }, "influence">;
export type DiagramEdge = PipeEdge | InfluenceEdge;

/** Material pipe. The path always starts at the valve; `fills` says which way material moves. */
function Pipe({ sourceX, sourceY, targetX, targetY, data }: EdgeProps<PipeEdge>) {
  const animator = useContext(AnimatorContext);
  const { flow, end, fills, lit } = data!;
  const ref = useCallback(
    (element: SVGPathElement) => animator?.registerPipe(flow, element, fills ? 1 : -1),
    [animator, flow, fills],
  );
  const points = routePipe({ x: sourceX, y: sourceY }, { x: targetX, y: targetY, ...end });
  const path = roundedPath(points);
  const tip = points.at(-1)!;
  const before = points.at(-2)!;
  const angle = (Math.atan2(tip.y - before.y, tip.x - before.x) * 180) / Math.PI;
  return (
    <g fill="none">
      <path d={path} stroke={lit ? "var(--dye)" : "var(--line-strong)"} strokeWidth={11} />
      <path d={path} stroke="var(--panel)" strokeWidth={8} />
      {animator && (
        <path
          ref={ref}
          d={path}
          stroke="var(--water)"
          strokeWidth={0}
          strokeDasharray="10 8"
          style={{ strokeWidth: 0 }}
        />
      )}
      {fills && (
        <path
          d="M-13,-9L0,0L-13,9z"
          transform={`translate(${tip.x},${tip.y}) rotate(${angle})`}
          fill={lit ? "var(--dye)" : "var(--ink)"}
        />
      )}
    </g>
  );
}

function Influence({ sourceX, sourceY, targetX, targetY, data }: EdgeProps<InfluenceEdge>) {
  const { from, to, polarity, lit, open } = data!;
  const { path, sign } = influenceCurve({ x: sourceX, y: sourceY, ...from }, { x: targetX, y: targetY, ...to });
  const color = open ? "var(--warn)" : lit ? "var(--dye)" : "var(--line-strong)";
  return (
    <g>
      <path
        d={path}
        fill="none"
        stroke={color}
        strokeWidth={lit || open ? 2.2 : 1.3}
        strokeDasharray={open ? "6 5" : undefined}
        markerEnd={`url(#arrow${lit ? "-lit" : ""})`}
      />
      {polarity !== "?" && (
        <text
          x={sign.x}
          y={sign.y}
          textAnchor="middle"
          dominantBaseline="central"
          fontSize={15}
          fontWeight={700}
          fill={lit ? "var(--dye)" : "var(--muted)"}
          stroke="var(--panel)"
          strokeWidth={3}
          paintOrder="stroke"
        >
          {polarity === "+" ? "+" : "\u2212"}
        </text>
      )}
    </g>
  );
}

export function ArrowMarkers() {
  return (
    <svg aria-hidden className="absolute size-0">
      <defs>
        {[
          { id: "arrow", color: "var(--line-strong)" },
          { id: "arrow-lit", color: "var(--dye)" },
        ].map(({ id, color }) => (
          <marker
            key={id}
            id={id}
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="9"
            markerHeight="9"
            markerUnits="userSpaceOnUse"
            orient="auto"
          >
            <path d="M0,1L9,5L0,9z" fill={color} />
          </marker>
        ))}
      </defs>
    </svg>
  );
}

export const edgeTypes = { pipe: Pipe, influence: Influence };
