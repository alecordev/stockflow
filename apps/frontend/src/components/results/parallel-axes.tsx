"use client";

import type { PolicyResult } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import { heightOf, objectiveRanges } from "@/lib/policy";

const SIZE = { width: 640, height: 260 };
const EDGE = { top: 8, bottom: 8 };

/** One axis for each goal, all with "better" at the top; a policy is a line across them. */
export function ParallelAxes({
  result,
  names,
  selected,
  onSelect,
  color,
}: {
  result: PolicyResult;
  names: readonly string[];
  selected: number;
  onSelect: (index: number) => void;
  color: string;
}) {
  const ranges = objectiveRanges(result);
  const { objectives, front, baseline } = result;
  // Each axis stands in the middle of its share of the width, like its name below.
  const across = (index: number) => ((index + 0.5) * SIZE.width) / objectives.length;
  const up = (value: number, index: number) =>
    EDGE.top + (1 - heightOf(value, ranges[index]!, objectives[index]!.goal)) * (SIZE.height - EDGE.top - EDGE.bottom);
  const line = (values: readonly number[]) => values.map((value, index) => `${across(index)},${up(value, index)}`).join(" ");
  const chosen = front[selected]!;
  // Numbers are text outside of the drawing, which shrinks on a phone.
  const limits = (end: "best" | "worst") => (
    <div className="flex text-center text-sm text-muted">
      {objectives.map((objective, index) => (
        <span key={index} className="flex-1">
          {formatNumber((objective.goal === "maximize") === (end === "best") ? ranges[index]!.max : ranges[index]!.min, 3)}
        </span>
      ))}
    </div>
  );
  return (
    <div>
      {limits("best")}
      <svg
        viewBox={`0 0 ${SIZE.width} ${SIZE.height}`}
        className="w-full"
        role="img"
        aria-label={`Policies across ${names.join(", ")}; better is higher. The table below lists and selects them.`}
      >
        {objectives.map((_, index) => (
          <line key={index} x1={across(index)} x2={across(index)} y1={EDGE.top} y2={SIZE.height - EDGE.bottom} stroke="var(--line-strong)" />
        ))}
        {front.map((point, index) => (
          <g key={index} className="group cursor-pointer" onClick={() => onSelect(index)}>
            <title>{`Policy ${index + 1}: ${point.objectives.map((value, at) => `${names[at]} ${formatNumber(value)}`).join(", ")}`}</title>
            <polyline points={line(point.objectives)} fill="none" stroke="transparent" strokeWidth={12} />
            <polyline points={line(point.objectives)} fill="none" stroke={color} strokeWidth={1.5} className="opacity-35 group-hover:opacity-100" />
          </g>
        ))}
        <g className="pointer-events-none" fill="none">
          <polyline points={line(baseline)} stroke="var(--ink)" strokeWidth={2} strokeDasharray="6 5" />
          <polyline points={line(chosen.objectives)} stroke={color} strokeWidth={3.5} />
          {chosen.objectives.map((value, index) => (
            <circle key={index} cx={across(index)} cy={up(value, index)} r={5.5} fill={color} stroke="var(--panel)" strokeWidth={2} />
          ))}
        </g>
      </svg>
      {limits("worst")}
      <ol className="mt-1 flex justify-between text-center text-sm">
        {names.map((name, index) => (
          <li key={index} className="flex-1 px-1 leading-tight">
            {name}
            <span className="block text-muted">{objectives[index]!.goal === "maximize" ? "more is better" : "less is better"}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}
