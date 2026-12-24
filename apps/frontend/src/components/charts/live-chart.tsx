"use client";

import { useMemo, useState } from "react";
import { CHART_THEMES } from "@/lib/chart-theme";
import { formatNumber } from "@/lib/format";
import { timeCell, timeHeading } from "@/lib/dates";
import { useReducedMotion, useThemeName } from "@/lib/hooks";
import type { Span } from "@/lib/rules";
import type { Panel } from "@/lib/panels";
import { locate, sample } from "@/lib/playback";
import { useCalendar } from "./calendar";
import { ChartCard, DataTable, sampleRows } from "./chart-card";
import { EChart } from "./echart";
import { Legend } from "./legend";
import { phaseOption, timeOption } from "./options";

/** A chart whose curves glide to new values, with an earlier result kept faintly behind them. */
export function LiveChart({
  panel,
  times,
  timeUnit,
  ghost = null,
  window,
  marks,
  spans,
  at,
  menu,
  className = "h-60",
}: {
  panel: Panel;
  times: readonly number[];
  timeUnit: string;
  ghost?: { panel: Panel; times: readonly number[] } | null;
  window?: { from: number; to: number };
  marks?: readonly number[];
  spans?: readonly Span[];
  /** Time whose values the legend shows; the last one by default. */
  at?: number;
  menu?: React.ReactNode;
  className?: string;
}) {
  const theme = CHART_THEMES[useThemeName()];
  const calendar = useCalendar();
  const transition = useReducedMotion() ? 0 : 180;
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const phase = panel.series.some((series) => series.x);
  const option = useMemo(() => {
    const ghosts = ghost ? { times: ghost.times, series: ghost.panel.series } : null;
    return phase
      ? phaseOption(panel, hidden, theme, ghosts, transition)
      : timeOption({ panel, hidden, times, timeUnit, calendar, theme, ghosts, transition, window, marks, spans });
  }, [panel, hidden, times, timeUnit, calendar, theme, ghost, transition, window, marks, spans, phase]);
  const toggle = (key: string) => {
    const next = new Set(hidden);
    if (!next.delete(key) && next.size < panel.series.length - 1) next.add(key);
    setHidden(next);
  };
  return (
    <ChartCard
      title={panel.title}
      unit={panel.unit}
      menu={menu}
      table={() => (
        <DataTable
          caption={panel.title}
          columns={[timeHeading(timeUnit, calendar), ...panel.series.map((series) => series.name)]}
          rows={sampleRows(times.length).map((row) => [
            timeCell(times[row], calendar),
            ...panel.series.map((series) => formatNumber(series.values[row])),
          ])}
        />
      )}
    >
      {(panel.series.length > 1 || !phase) && (
        <Legend
          series={panel.series}
          kind={panel.kind}
          hidden={hidden}
          theme={theme}
          onToggle={toggle}
          registerValue={(key, element) => {
            const values = panel.series.find((series) => series.key === key)?.values ?? [];
            if (element) element.textContent = formatNumber(at === undefined ? values.at(-1) : sample(values, locate(times, at)));
          }}
        />
      )}
      <EChart
        option={option}
        label={phase ? `${panel.title}, phase plot against ${panel.xLabel}` : `${panel.title}, chart over time`}
        className={className}
        morph
      />
    </ChartCard>
  );
}
