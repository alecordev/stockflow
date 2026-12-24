"use client";

import { useMemo } from "react";
import type { DataImport, Definition } from "@/lib/api";
import { CHART_THEMES } from "@/lib/chart-theme";
import { calendarFrom, dateLabel, formatDate, parseDate, timeCell, timeHeading, type Calendar } from "@/lib/dates";
import { readTime } from "@/lib/definition";
import { formatNumber, plural } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { humanize } from "@/lib/names";
import { readPoints } from "@/lib/measurements";
import { measuredOption } from "../charts/analysis-options";
import { ChartCard, DataTable, sampleRows } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { Notice } from "../ui/feedback";

/** An axis that already counts in moments, for points that the file gives as dates. */
const MOMENTS: Calendar = { stampAt: (time) => time, timeAt: (stamp) => stamp, fine: false };

/** What the import made of the file: one chart and one line of facts for each series, and warnings. */
export function ImportResult({ result, definition }: { result: DataImport; definition: Definition }) {
  return (
    <>
      {result.warnings.length > 0 && (
        <Notice tone="warn">
          <p className="font-semibold">Please check</p>
          <ul className="mt-1 list-disc pl-5">
            {result.warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
        </Notice>
      )}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 md:grid-cols-2">
        {result.series.map((series) => (
          <SeriesCard key={series.name} series={series} result={result} definition={definition} />
        ))}
      </div>
    </>
  );
}

function SeriesCard({ series, result, definition }: { series: DataImport["series"][number]; result: DataImport; definition: Definition }) {
  const theme = CHART_THEMES[useThemeName()];
  const time = useMemo(() => readTime(definition), [definition]);
  const { points, calendar } = useMemo(() => {
    const found = readPoints(result.source, result.format, series.name);
    const stamps = found.map((point) => parseDate(point.time));
    const dated = found.length > 0 && stamps.every((stamp) => stamp !== null);
    return {
      points: found
        .map((point, index) => [dated ? stamps[index]! : Number(point.time), point.value] as [number, number])
        .filter(([at]) => Number.isFinite(at)),
      calendar: dated ? MOMENTS : calendarFrom(time),
    };
  }, [result, series.name, time]);
  const option = useMemo(() => measuredOption({ points, timeUnit: time.unit, calendar }, theme), [points, time.unit, calendar, theme]);
  const write = (at: number) => (calendar === MOMENTS ? formatDate(at) : calendar ? dateLabel(calendar, at) : `${time.unit || "time"} ${formatNumber(at)}`);
  const [first, last] = [points[0]?.[0] ?? null, points.at(-1)?.[0] ?? null];
  return (
    <ChartCard
      title={humanize(series.name)}
      table={() => (
        <DataTable
          caption={`Measurements of ${humanize(series.name)}`}
          columns={[timeHeading(time.unit, calendar), "Value"]}
          rows={sampleRows(points.length, 500).map((row) => [timeCell(points[row]![0], calendar), formatNumber(points[row]![1])])}
        />
      )}
    >
      <p className="text-sm text-muted">
        {plural(series.points, "point")}
        {first !== null && last !== null && `, ${write(first)} to ${write(last)}`}, values {formatNumber(series.minimum)} to {formatNumber(series.maximum)}
        {series.skipped > 0 && `. ${plural(series.skipped, "empty cell")} left out`}
        {series.replaced && ". Replaces the series with this name"}.
      </p>
      {points.length > 0 ? (
        <EChart option={option} className="h-56" label={`${plural(series.points, "measurement")} of ${humanize(series.name)} over time`} />
      ) : (
        <p className="py-6 text-sm">The points cannot be drawn before the model is saved.</p>
      )}
    </ChartCard>
  );
}
