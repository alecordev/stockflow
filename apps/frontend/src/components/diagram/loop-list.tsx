"use client";

import type { Graph } from "@/lib/api";

const NAMES = { R: "Reinforcing", B: "Balancing", "?": "Undetermined" } as const;

/** Feedback loops; hovering or focusing previews a loop in the diagram, pressing keeps it. */
export function LoopList({
  graph,
  pinned,
  onPreview,
  onPin,
}: {
  graph: Graph;
  pinned: number | null;
  onPreview: (index: number | null) => void;
  onPin: (index: number | null) => void;
}) {
  if (graph.loops.length === 0) {
    return <p className="p-4 text-sm text-muted">This model has no feedback loops.</p>;
  }
  const labels = new Map(graph.nodes.map((node) => [node.id, node.label]));
  return (
    <ol className="flex flex-col p-2">
      {graph.loops.map((loop, index) => (
        <li key={index}>
          <button
            type="button"
            aria-pressed={pinned === index}
            onClick={() => onPin(pinned === index ? null : index)}
            onPointerEnter={() => onPreview(index)}
            onPointerLeave={() => onPreview(null)}
            onFocus={() => onPreview(index)}
            onBlur={() => onPreview(null)}
            className={`flex w-full gap-3 rounded-md px-2 py-2 text-left text-sm ${pinned === index ? "bg-ink text-panel" : "hover:bg-ink/8"}`}
          >
            <LoopBadge polarity={loop.polarity} />
            <span className="min-w-0">
              <span className="block font-semibold">{NAMES[loop.polarity]}</span>
              <span className={`block wrap-anywhere ${pinned === index ? "" : "text-muted"}`}>
                {loop.nodes.map((id) => labels.get(id) ?? id).join(" › ")}
              </span>
            </span>
          </button>
        </li>
      ))}
    </ol>
  );
}

/** The usual circular-arrow symbol with R or B inside. */
export function LoopBadge({ polarity }: { polarity: "R" | "B" | "?" }) {
  return (
    <svg viewBox="0 0 28 28" aria-hidden className="mt-0.5 size-7 shrink-0">
      <path
        d="M23.500 11a10 10 0 1 0 .3 5.500"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        transform={polarity === "B" ? "matrix(-1 0 0 1 28 0)" : undefined}
      />
      <path
        d="M25.500 5.500v6.500h-6.500z"
        fill="currentColor"
        transform={polarity === "B" ? "matrix(-1 0 0 1 28 0)" : undefined}
      />
      <text x="14" y="14.500" textAnchor="middle" dominantBaseline="central" fontSize="12" fontWeight="700" fill="currentColor">
        {polarity}
      </text>
    </svg>
  );
}
