"use client";

import { Plus, X } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { formatCompact, formatNumber } from "@/lib/format";
import { addPoint, axisTicks, curveOf, movePoint, plotRange, type TablePoint } from "@/lib/table";
import { Button } from "../ui/button";
import { Field, NumberInput, Select } from "../ui/field";

const SIZE = { width: 320, height: 200 };
const EDGE = { left: 40, right: 12, top: 10, bottom: 24 };

/** A table function as a small chart: drag points, press an empty place to add one. */
export function LookupEditor({
  points,
  mode,
  onPoints,
  onMode,
}: {
  points: readonly TablePoint[];
  mode: string;
  /** `gesture` stays the same during one drag, so that it can be undone as one step. */
  onPoints: (points: TablePoint[], gesture: string) => void;
  onMode: (mode: string) => void;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const [active, setActive] = useState<number | null>(null);
  // The scale stands still while a point is dragged; otherwise it would run away from the pointer.
  const [frozen, setFrozen] = useState<ReturnType<typeof plotRange> | null>(null);
  const gesture = useRef(0);
  const live = useMemo(() => plotRange(points), [points]);
  const range = frozen ?? live;
  const inner = { width: SIZE.width - EDGE.left - EDGE.right, height: SIZE.height - EDGE.top - EDGE.bottom };
  const toX = (x: number) => EDGE.left + ((x - range.x[0]) / (range.x[1] - range.x[0])) * inner.width;
  const toY = (y: number) => EDGE.top + (1 - (y - range.y[0]) / (range.y[1] - range.y[0])) * inner.height;
  const fromEvent = (event: React.PointerEvent): TablePoint => {
    const box = svg.current!.getBoundingClientRect();
    const across = (((event.clientX - box.left) / box.width) * SIZE.width - EDGE.left) / inner.width;
    const down = (((event.clientY - box.top) / box.height) * SIZE.height - EDGE.top) / inner.height;
    const place = (share: number, [min, max]: readonly [number, number]) => {
      const step = 10 ** Math.floor(Math.log10((max - min) / 100));
      return Number((Math.round((min + share * (max - min)) / step) * step).toPrecision(8));
    };
    return [place(across, range.x), place(1 - down, range.y)];
  };
  const change = (next: TablePoint[]) => onPoints(next, `points:${gesture.current}`);
  const shown = curveOf(points, mode, range.x);

  return (
    <div className="flex flex-col gap-3">
      <svg
        ref={svg}
        viewBox={`0 0 ${SIZE.width} ${SIZE.height}`}
        role="group"
        aria-label="Chart of the table function"
        className="w-full touch-none rounded-md border border-line bg-panel select-none"
        onPointerDown={(event) => {
          if (event.button !== 0) return;
          event.preventDefault();
          gesture.current += 1;
          setFrozen(live);
          event.currentTarget.setPointerCapture(event.pointerId);
          const hit = (event.target as SVGElement).dataset.index;
          if (hit !== undefined) return setActive(Number(hit));
          const added = addPoint(points, fromEvent(event));
          setActive(added.index);
          change(added.points);
        }}
        onPointerMove={(event) => {
          if (active !== null && frozen) change(movePoint(points, active, fromEvent(event)));
        }}
        onPointerUp={() => setFrozen(null)}
        onPointerCancel={() => setFrozen(null)}
      >
        {axisTicks(range.y).map((value) => (
          <g key={`y${value}`}>
            <line x1={EDGE.left} x2={SIZE.width - EDGE.right} y1={toY(value)} y2={toY(value)} stroke="var(--line)" />
            <text x={EDGE.left - 6} y={toY(value)} textAnchor="end" dominantBaseline="central" fontSize={11} fill="var(--muted)">
              {formatCompact(value)}
            </text>
          </g>
        ))}
        {axisTicks(range.x).map((value) => (
          <text key={`x${value}`} x={toX(value)} y={SIZE.height - 8} textAnchor="middle" fontSize={11} fill="var(--muted)">
            {formatCompact(value)}
          </text>
        ))}
        <polyline
          points={shown.map(([x, y]) => `${toX(x)},${toY(y)}`).join(" ")}
          fill="none"
          stroke="var(--water)"
          strokeWidth={2}
          strokeLinejoin="round"
        />
        {points.map(([x, y], index) => (
          <g key={index}>
            <circle
              cx={toX(x)}
              cy={toY(y)}
              r={active === index ? 7 : 5}
              fill="var(--panel)"
              stroke={active === index ? "var(--dye)" : "var(--ink)"}
              strokeWidth={2}
            />
            <circle cx={toX(x)} cy={toY(y)} r={14} data-index={index} fill="transparent" className="cursor-move">
              <title>{`${formatNumber(x)}, ${formatNumber(y)}`}</title>
            </circle>
          </g>
        ))}
      </svg>
      <div className="max-h-52 overflow-y-auto rounded-md border border-line p-2">
        <div className="grid grid-cols-[1fr_1fr_1.75rem] items-center gap-1.5 text-sm">
          <span className="text-muted">Input</span>
          <span className="text-muted">Output</span>
          <span />
          {points.map(([x, y], index) => {
            const set = (point: TablePoint) => {
              gesture.current += 1;
              change(movePoint(points, index, point));
            };
            return (
              <div key={index} className="contents" onFocus={() => setActive(index)}>
                <NumberInput className="!h-8" aria-label={`Input of point ${index + 1}`} value={x} onChange={(next) => next !== undefined && set([next, y])} />
                <NumberInput className="!h-8" aria-label={`Output of point ${index + 1}`} value={y} onChange={(next) => next !== undefined && set([x, next])} />
                <Button
                  variant="quiet"
                  size="icon"
                  className="!size-7"
                  disabled={points.length === 1}
                  aria-label={`Remove point ${index + 1}`}
                  onClick={() => {
                    gesture.current += 1;
                    setActive(null);
                    change(points.filter((_, at) => at !== index));
                  }}
                >
                  <X aria-hidden className="size-3.5" />
                </Button>
              </div>
            );
          })}
        </div>
      </div>
      <div className="flex flex-col items-start gap-3 [&>:first-child]:w-full">
        <Field label="Between and beyond points">
          <Select value={mode} onChange={(event) => onMode(event.target.value)}>
            <option value="linear">Straight lines, ends held</option>
            <option value="hold">Hold the last value</option>
            <option value="extrapolate">Straight lines, continued</option>
          </Select>
        </Field>
        <Button
          size="sm"
          className="!h-9"
          onClick={() => {
            const [last, before] = [points.at(-1) ?? [0, 0], points.at(-2)];
            gesture.current += 1;
            change([...points, [last[0] + (before ? last[0] - before[0] || 1 : 1), last[1]]]);
          }}
        >
          <Plus aria-hidden className="size-4" /> Add a point
        </Button>
      </div>
    </div>
  );
}
