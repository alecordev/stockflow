"use client";

import { ChevronRight } from "lucide-react";
import { useCallback, useMemo, useRef, useState } from "react";
import type { Causes, Dataset, Run, SeriesResult } from "@/lib/api";
import { barsOf, startRange } from "@/lib/causes";
import { CHART_THEMES } from "@/lib/chart-theme";
import { dateLabel } from "@/lib/dates";
import { formatNumber } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import type { LabelLookup } from "@/lib/names";
import { planPanels } from "@/lib/panels";
import { locate } from "@/lib/playback";
import { useCauses } from "@/lib/queries";
import { useCalendar } from "../charts/calendar";
import { EChart } from "../charts/echart";
import { PLOT, timeOption } from "../charts/options";
import { ErrorNotice, Loading } from "../ui/feedback";
import { Field, NumberInput, Select } from "../ui/field";

type Range = { from: number; to: number };

/** Follows a change upstream: what moved this variable, what moved that, and so on. */
export function CauseTracer({
  run,
  result,
  dataset,
  labels,
  onSelect,
}: {
  run: Run;
  result: SeriesResult;
  dataset: Dataset;
  labels: LabelLookup;
  /** Shows the traced variable in the diagram. */
  onSelect: (id: string) => void;
}) {
  const theme = CHART_THEMES[useThemeName()];
  const times = result.time.values;
  const calendar = useCalendar();
  const kinds = useMemo(() => new Map(result.variables.map((variable) => [variable.id, variable.kind])), [result.variables]);
  const computed = useMemo(
    () => Object.keys(dataset.series).filter((id) => !["constant", "data", "lookup"].includes(kinds.get(id) ?? "")),
    [dataset, kinds],
  );
  const [trail, setTrail] = useState<string[]>(() => {
    const first = computed.find((id) => kinds.get(id) === "stock") ?? computed[0];
    return first ? [first] : [];
  });
  const variable = trail.at(-1);
  const [range, setRange] = useState<Range>(() => startRange(times, dataset.series[variable ?? ""] ?? []));
  const [dragging, setDragging] = useState(false);
  const usable = variable !== undefined && range.to > range.from && !dragging;
  const causes = useCauses(run.id, usable ? { variable, ...range, dataset: dataset.name } : null);

  const panel = useMemo(() => {
    if (variable === undefined) return null;
    const spec = { id: null, title: labels(variable).label, kind: "line" as const, x: "time", y: [variable] };
    return planPanels(spec, [dataset], new Set([dataset.name]), labels)[0] ?? null;
  }, [variable, dataset, labels]);
  const option = useMemo(
    () => panel && { ...timeOption({ panel, hidden: new Set(), times, timeUnit: result.time.unit, calendar, theme }), dataZoom: [] },
    [panel, times, result.time.unit, calendar, theme],
  );
  if (variable === undefined || !option) return null;

  const go = (next: string[]) => {
    setTrail(next);
    onSelect(next.at(-1)!);
  };
  const { label, unit } = labels(variable);
  return (
    <section aria-labelledby="causes" className="flex min-w-0 flex-col gap-3 rounded-lg border border-line bg-panel p-4">
      <div className="flex flex-wrap items-end gap-3">
        <h3 id="causes" className="mr-auto pb-1.5">
          Why did it change?
        </h3>
        <Field label="Variable">
          <Select value={variable} onChange={(event) => go([event.target.value])}>
            {computed.map((id) => (
              <option key={id} value={id}>
                {labels(id).label}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      {trail.length > 1 && (
        <nav aria-label="Trace">
          <ol className="flex flex-wrap items-center gap-1 text-sm">
            {trail.map((id, index) => (
              <li key={index} className="flex items-center gap-1">
                {index > 0 && <ChevronRight aria-hidden className="size-3.5 text-muted" />}
                {index === trail.length - 1 ? (
                  <span aria-current="step" className="font-semibold">
                    {labels(id).label}
                  </span>
                ) : (
                  <button type="button" className="underline underline-offset-4" onClick={() => go(trail.slice(0, index + 1))}>
                    {labels(id).label}
                  </button>
                )}
              </li>
            ))}
          </ol>
        </nav>
      )}
      <div className="relative">
        <EChart option={option} label={`${label} over time`} className="h-48" />
        <RangeOverlay times={times} range={range} onRange={setRange} onDragging={setDragging} />
      </div>
      <div className={`flex flex-wrap gap-3 ${calendar ? "items-center" : "items-end"}`}>
        <div className="w-28">
          <Field label="From time" hint={calendar ? dateLabel(calendar, range.from) : undefined}>
            <NumberInput value={range.from} onChange={(from) => from !== undefined && setRange({ ...range, from })} />
          </Field>
        </div>
        <div className="w-28">
          <Field label="To time" hint={calendar ? dateLabel(calendar, range.to) : undefined}>
            <NumberInput value={range.to} onChange={(to) => to !== undefined && setRange({ ...range, to })} />
          </Field>
        </div>
        <p className="pb-2 text-sm text-muted">Or drag across the chart.</p>
      </div>
      {range.to <= range.from && <p className="text-sm text-bad">Choose an end after the start.</p>}
      {causes.isError && <ErrorNotice title="The causes could not be traced" error={causes.error} />}
      {causes.isPending && usable && <Loading what="causes" />}
      {causes.data && !causes.isError && (
        <div className={causes.isPlaceholderData || dragging ? "opacity-50" : ""}>
          <CauseBars
            causes={causes.data}
            unit={unit}
            label={labels(causes.data.variable).label}
            canTrace={(id) => computed.includes(id)}
            onTrace={(id) => go([...trail, id])}
          />
        </div>
      )}
    </section>
  );
}

/** Lies exactly over the plot; a drag marks a stretch of time. */
function RangeOverlay({
  times,
  range,
  onRange,
  onDragging,
}: {
  times: readonly number[];
  range: Range;
  onRange: (range: Range) => void;
  onDragging: (dragging: boolean) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const origin = useRef<number | null>(null);
  const [first, last] = [times[0]!, times.at(-1)!];
  const share = (time: number) => Math.min(1, Math.max(0, (time - first) / (last - first || 1))) * 100;
  const timeAt = useCallback(
    (event: React.PointerEvent) => {
      const box = host.current!.getBoundingClientRect();
      const at = locate(times, first + ((event.clientX - box.left) / box.width) * (last - first));
      return times[Math.min(times.length - 1, at.index + Math.round(at.fraction))]!;
    },
    [times, first, last],
  );
  const stop = () => {
    origin.current = null;
    onDragging(false);
  };
  return (
    <div
      ref={host}
      aria-hidden
      className="absolute cursor-ew-resize touch-pan-y"
      style={{ ...PLOT }}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        event.currentTarget.setPointerCapture(event.pointerId);
        origin.current = timeAt(event);
      }}
      onPointerMove={(event) => {
        if (origin.current === null) return;
        const time = timeAt(event);
        if (time === origin.current) return;
        onDragging(true);
        onRange({ from: Math.min(time, origin.current), to: Math.max(time, origin.current) });
      }}
      onPointerUp={stop}
      onPointerCancel={stop}
    >
      <span
        className="absolute inset-y-0 border-x-2 border-dye bg-dye/12"
        style={{ left: `${share(range.from)}%`, right: `${100 - share(range.to)}%` }}
      />
    </div>
  );
}

function CauseBars({
  causes,
  unit,
  label,
  canTrace,
  onTrace,
}: {
  causes: Causes;
  unit: string;
  label: string;
  canTrace: (id: string) => boolean;
  onTrace: (id: string) => void;
}) {
  const { bars, zero } = useMemo(() => barsOf(causes), [causes]);
  const change = causes.after - causes.before;
  const signed = (value: number) => `${value > 0 ? "+" : value < 0 ? "−" : ""}${formatNumber(Math.abs(value))}`;
  return (
    <>
      <p className="text-sm">
        <span className="font-semibold">{label}</span> went from {formatNumber(causes.before)} to {formatNumber(causes.after)} {unit} (
        {signed(change)}).{bars.length > 0 && " These parts add up to the change:"}
      </p>
      <ul className="mt-2 flex flex-col">
        {bars.map((bar) => {
          const traceable = bar.id !== null && canTrace(bar.id);
          const body = (
            <>
              <span className="col-span-2 flex items-center gap-1 sm:col-span-1">
                <span className="min-w-0 wrap-anywhere">{bar.label}</span>
                {traceable && <ChevronRight aria-hidden className="size-3.5 shrink-0 text-muted" />}
              </span>
              <span aria-hidden className="relative h-4">
                <span className="absolute inset-y-[-3px] w-px bg-line-strong" style={{ left: `${zero}%` }} />
                <span
                  className={`absolute inset-y-0 ${bar.value < 0 ? "rounded-l-[4px] bg-negative" : "rounded-r-[4px] bg-positive"}`}
                  style={{ left: `${bar.left}%`, width: `${bar.width}%` }}
                />
              </span>
              <span className="tabular text-right font-semibold">{signed(bar.value)}</span>
            </>
          );
          const grid = "grid w-full grid-cols-[minmax(0,1fr)_5rem] items-center gap-x-3 gap-y-1 rounded-md px-2 py-1.5 text-left text-sm sm:grid-cols-[10rem_minmax(0,1fr)_5rem]";
          return (
            <li key={bar.id ?? "other"} title={bar.detail}>
              {traceable ? (
                <button type="button" className={`${grid} hover:bg-ink/8`} onClick={() => onTrace(bar.id!)}>
                  {body}
                </button>
              ) : (
                <div className={grid}>{body}</div>
              )}
            </li>
          );
        })}
      </ul>
      {bars.length === 0 && <p className="mt-2 text-sm text-muted">Nothing in the model changed it during this time.</p>}
      {bars.some((bar) => bar.id !== null && canTrace(bar.id)) && (
        <p className="mt-1 text-sm text-muted">Press a cause to see what changed it in turn.</p>
      )}
    </>
  );
}

