"use client";

import { useCallback, useMemo, useRef, useState } from "react";
import { CHART_THEMES } from "@/lib/chart-theme";
import { formatNumber, plural } from "@/lib/format";
import { timeCell, timeHeading } from "@/lib/dates";
import { useThemeName } from "@/lib/hooks";
import type { Panel } from "@/lib/panels";
import { locate, sample, type PlaybackClock } from "@/lib/playback";
import type { Span } from "@/lib/rules";
import { AddChart } from "../stories/add-to-story";
import { useCalendar } from "./calendar";
import { ChartCard, DataTable, sampleRows } from "./chart-card";
import { ChartMenu } from "./chart-menu";
import { EChart, type ECharts } from "./echart";
import { Legend } from "./legend";
import { phaseOption, phasePoints, timeOption } from "./options";
import { useFrame } from "./use-clock";
import { Veil, type TimeWindow } from "./veil";

type PanelChartProps = {
  panel: Panel;
  times: readonly number[];
  timeUnit: string;
  clock: PlaybackClock;
  runId: string;
  spans?: readonly Span[];
};

/** One chart of a run: a time chart or a phase plot, its legend, table view and downloads. */
export function PanelChart({ panel, times, timeUnit, clock, runId, spans }: PanelChartProps) {
  const theme = CHART_THEMES[useThemeName()];
  const calendar = useCalendar();
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const values = useRef(new Map<string, HTMLElement>());
  const chartRef = useRef<ECharts | null>(null);
  const phase = panel.series.some((series) => series.x);

  const toggle = (key: string) =>
    setHidden((current) => {
      const next = new Set(current);
      if (!next.delete(key) && next.size < panel.series.length - 1) next.add(key);
      return next;
    });
  const registerValue = useCallback((key: string, element: HTMLElement | null) => {
    if (element) values.current.set(key, element);
    else values.current.delete(key);
  }, []);

  const writeValues = useCallback(
    (time: number) => {
      const at = locate(times, time);
      for (const series of panel.series) {
        const element = values.current.get(series.key);
        if (element) element.textContent = formatNumber(sample(series.values, at));
      }
    },
    [panel, times],
  );
  useFrame(clock, writeValues);

  const table = () => {
    const rows = sampleRows(times.length);
    const columns = [timeHeading(timeUnit, calendar)];
    for (const series of panel.series) {
      if (phase) columns.push(panel.series.length > 1 ? `${panel.xLabel}, ${series.name}` : panel.xLabel);
      columns.push(phase ? (panel.series.length > 1 ? `${panel.unit}, ${series.name}` : panel.unit) : series.name);
    }
    columns.push(...panel.references.map(({ name }) => name));
    return (
      <DataTable
        caption={panel.title}
        columns={columns}
        rows={rows.map((row) => [
          timeCell(times[row], calendar),
          ...panel.series.flatMap((series) =>
            series.x
              ? [formatNumber(series.x[row]), formatNumber(series.values[row])]
              : [formatNumber(series.values[row])],
          ),
          ...panel.references.map(({ value }) => formatNumber(value)),
        ])}
      />
    );
  };

  const common = { panel, hidden, clock, theme, chartRef };
  return (
    <ChartCard
      title={panel.title}
      unit={panel.unit}
      table={table}
      menu={
        <>
          <AddChart panel={panel} />
          <ChartMenu runId={runId} chartId={panel.chartId} title={panel.title} chart={chartRef} />
        </>
      }
    >
      {(panel.series.length > 1 || !phase) && (
        <Legend
          series={panel.series}
          kind={panel.kind}
          hidden={hidden}
          theme={theme}
          onToggle={toggle}
          registerValue={registerValue}
        />
      )}
      {phase ? (
        <PhasePlot {...common} times={times} />
      ) : (
        <TimePlot {...common} times={times} timeUnit={timeUnit} spans={spans} />
      )}
      {panel.omitted > 0 && (
        <p className="text-sm text-muted">
          {plural(panel.omitted, "more series is", "more series are")} not drawn. Pick them under Explore variables.
        </p>
      )}
    </ChartCard>
  );
}

type PlotProps = {
  panel: Panel;
  hidden: ReadonlySet<string>;
  times: readonly number[];
  clock: PlaybackClock;
  theme: (typeof CHART_THEMES)["light"];
  chartRef: React.RefObject<ECharts | null>;
};

function TimePlot({ panel, hidden, times, timeUnit, spans, clock, theme, chartRef }: PlotProps & { timeUnit: string; spans?: readonly Span[] }) {
  const full = useMemo<TimeWindow>(() => ({ from: times[0] ?? 0, to: times.at(-1) ?? 1 }), [times]);
  const [view, setView] = useState(full);
  const calendar = useCalendar();
  const option = useMemo(
    () => timeOption({ panel, hidden, times, timeUnit, calendar, theme, spans }),
    [panel, hidden, times, timeUnit, calendar, theme, spans],
  );
  const onReady = useCallback(
    (instance: ECharts) => {
      chartRef.current = instance;
      setView(full);
      const canvas = instance.getZr();
      const seek = (event: { offsetX: number; offsetY: number }) => {
        const point = [event.offsetX, event.offsetY];
        if (instance.containPixel("grid", point)) clock.seek(instance.convertFromPixel("grid", point)[0]!);
      };
      const reset = () => instance.dispatchAction({ type: "dataZoom", start: 0, end: 100 });
      const onZoom = (raw: unknown) => {
        const event = raw as { start?: number; end?: number; batch?: { start: number; end: number }[] };
        const { start = 0, end = 100 } = event.batch?.[0] ?? event;
        const span = full.to - full.from;
        setView({ from: full.from + (span * start) / 100, to: full.from + (span * end) / 100 });
      };
      canvas.on("click", seek);
      canvas.on("dblclick", reset);
      instance.on("datazoom", onZoom);
      return () => {
        if (instance.isDisposed()) return;
        canvas.off("click", seek);
        canvas.off("dblclick", reset);
        instance.off("datazoom", onZoom);
      };
    },
    [chartRef, clock, full],
  );
  return (
    <div className="relative">
      <EChart option={option} label={`${panel.title}, chart over time`} onReady={onReady} />
      <Veil clock={clock} view={view} />
    </div>
  );
}

function PhasePlot({ panel, hidden, times, clock, theme, chartRef }: PlotProps) {
  const option = useMemo(() => phaseOption(panel, hidden, theme), [panel, hidden, theme]);
  const onReady = useCallback(
    (instance: ECharts) => {
      chartRef.current = instance;
      const tracks = panel.series
        .filter((series) => !hidden.has(series.key))
        .map((series) => ({ series, points: phasePoints(series) }));
      let last = -1;
      return clock.onFrame((time) => {
        const at = locate(times, time);
        // The trail only changes when the clock passes a sample; the dot glides in between.
        const moved = at.index !== last;
        last = at.index;
        instance.setOption({
          series: tracks.flatMap(({ series, points }) => {
            const x = sample(series.x ?? [], at);
            const y = sample(series.values, at);
            const dot = { id: `${series.key}:dot`, data: x === null || y === null ? [] : [[x, y]] };
            return moved ? [{ id: `${series.key}:trail`, data: points.slice(0, at.index + 1) }, dot] : [dot];
          }),
        });
      });
    },
    [chartRef, clock, hidden, panel, times],
  );
  return <EChart option={option} label={`${panel.title}, phase plot against ${panel.xLabel}`} onReady={onReady} className="h-72" />;
}
