"use client";

import { useMemo } from "react";
import type { OptimizeResult } from "@/lib/api";
import { CHART_THEMES } from "@/lib/chart-theme";
import { formatNumber } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { createLabelLookup } from "@/lib/names";
import { ChartCard, DataTable, sampleRows } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { convergenceOption } from "../charts/options";

const AIMS = {
  maximize: "Maximized",
  minimize: "Minimized",
  fit: "Fitted",
} as const;

export function OptimizationSummary({ result }: { result: OptimizeResult }) {
  const themeName = useThemeName();
  const option = useMemo(
    () => convergenceOption(result.history, CHART_THEMES[themeName]),
    [result.history, themeName],
  );
  const labels = createLabelLookup(result.variables);
  const target = labels(result.variable);
  const before = result.datasets.find((dataset) => dataset.name === "base")?.parameters ?? {};
  const fit = result.goal === "fit";

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <section aria-labelledby="best" className="rounded-lg border border-line bg-panel p-4">
        <h2 id="best">
          {AIMS[result.goal]}: {target.label}
        </h2>
        <dl className="mt-3 flex flex-wrap gap-x-10 gap-y-3">
          <Figure label={fit ? "Remaining error" : "Optimized"} value={result.best.value} strong />
          <Figure label={fit ? "Error before" : "Before"} value={result.baseline} />
          <Figure label="Evaluations" value={result.evaluations} />
        </dl>
        <DataTable
          caption="Best parameters"
          className="mt-4 max-h-64"
          columns={["Constant", "Before", "Best"]}
          rows={Object.entries(result.best.parameters).map(([name, value]) => {
            const { label, unit } = labels(name);
            return [unit ? `${label} (${unit})` : label, formatNumber(before[name]), formatNumber(value)];
          })}
        />
      </section>
      <ChartCard
        title="Convergence"
        table={() => (
          <DataTable
            caption="Convergence"
            columns={["Evaluation", "Value", "Best so far"]}
            rows={sampleRows(result.history.length).map((row) => {
              const point = result.history[row]!;
              return [String(point.evaluation), formatNumber(point.value), formatNumber(point.best)];
            })}
          />
        )}
      >
        <ul className="flex gap-4 text-sm text-muted">
          <li className="flex items-center gap-2">
            <span aria-hidden className="h-[3px] w-4 rounded-full" style={{ background: CHART_THEMES[themeName].series[0] }} />
            Best so far
          </li>
          <li className="flex items-center gap-2">
            <span aria-hidden className="size-1.5 rounded-full" style={{ background: CHART_THEMES[themeName].axis }} />
            Each evaluation
          </li>
        </ul>
        <EChart option={option} label="Objective value against number of evaluations" className="h-60" />
      </ChartCard>
    </div>
  );
}

function Figure({ label, value, strong = false }: { label: string; value: number; strong?: boolean }) {
  return (
    <div className="flex flex-col-reverse">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className={`text-2xl ${strong ? "font-bold" : "font-medium"}`}>{formatNumber(value)}</dd>
    </div>
  );
}
