"use client";

import { useCallback, useMemo, useState } from "react";
import type { Band, ResultBase } from "@/lib/api";
import type { ChartTheme } from "@/lib/chart-theme";
import { timeCell, timeHeading } from "@/lib/dates";
import { formatNumber } from "@/lib/format";
import type { PlaybackClock } from "@/lib/playback";
import { useCalendar } from "./calendar";
import { ChartCard, DataTable, sampleRows } from "./chart-card";
import { EChart, type ECharts } from "./echart";
import { fanOption } from "./options";
import { Veil, type TimeWindow } from "./veil";

const NO_POINTS: readonly [number, number][] = [];

/** Percentiles of many runs over time, with measured values when there are some. */
export function BandChart({
  title = "Range over time",
  of,
  band,
  time,
  points = NO_POINTS,
  unit,
  label,
  clock,
  theme,
}: {
  title?: string;
  /** What the shares of the band count, such as runs. */
  of: string;
  band: Band;
  time: ResultBase["time"];
  points?: readonly [number, number][];
  label: string;
  unit: string;
  clock: PlaybackClock;
  theme: ChartTheme;
}) {
  const times = time.values;
  const calendar = useCalendar();
  const full = useMemo<TimeWindow>(() => ({ from: times[0]!, to: times.at(-1)! }), [times]);
  const [view, setView] = useState(full);
  const option = useMemo(() => fanOption(band, times, time.unit, theme, points, calendar), [band, times, time.unit, theme, points, calendar]);
  const onReady = useCallback(
    (chart: ECharts) => {
      setView(full);
      const canvas = chart.getZr();
      const reset = () => chart.dispatchAction({ type: "dataZoom", start: 0, end: 100 });
      const onZoom = (raw: unknown) => {
        const event = raw as { start?: number; end?: number; batch?: { start: number; end: number }[] };
        const { start = 0, end = 100 } = event.batch?.[0] ?? event;
        const span = full.to - full.from;
        setView({ from: full.from + (span * start) / 100, to: full.from + (span * end) / 100 });
      };
      canvas.on("dblclick", reset);
      chart.on("datazoom", onZoom);
      return () => {
        if (chart.isDisposed()) return;
        canvas.off("dblclick", reset);
        chart.off("datazoom", onZoom);
      };
    },
    [full],
  );
  const color = theme.series[0];
  return (
    <ChartCard
      title={title}
      unit={unit}
      table={() => (
        <DataTable
          caption={`Range of ${label} over time`}
          columns={[timeHeading(time.unit, calendar), "5%", "25%", "Median", "75%", "95%"]}
          rows={sampleRows(times.length).map((row) => [
            timeCell(times[row], calendar),
            ...[band.p05, band.p25, band.p50, band.p75, band.p95].map((values) => formatNumber(values[row])),
          ])}
        />
      )}
    >
      <ul className="flex flex-wrap gap-x-4 text-sm text-muted">
        {[
          { name: "Median", className: "h-[3px] w-4 rounded-full", opacity: 1 },
          { name: `Middle 50% of ${of}`, className: "size-3 rounded-[3px]", opacity: 0.45 },
          { name: `Middle 90% of ${of}`, className: "size-3 rounded-[3px]", opacity: 0.2 },
        ].map((item) => (
          <li key={item.name} className="flex items-center gap-2">
            <span aria-hidden className={item.className} style={{ background: color, opacity: item.opacity }} />
            {item.name}
          </li>
        ))}
        {points.length > 0 && (
          <li className="flex items-center gap-2">
            <span aria-hidden className="size-2 rounded-full bg-ink" /> Measured
          </li>
        )}
      </ul>
      <div className="relative">
        <EChart option={option} label={`${label}, spread over time`} onReady={onReady} className="h-72" />
        <Veil clock={clock} view={view} />
      </div>
    </ChartCard>
  );
}
