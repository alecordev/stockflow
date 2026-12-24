"use client";

import { useMemo } from "react";
import type { SensitivityResult } from "@/lib/api";
import { CHART_THEMES } from "@/lib/chart-theme";
import { formatNumber, plural } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { createLabelLookup } from "@/lib/names";
import type { PlaybackClock } from "@/lib/playback";
import { histogram } from "@/lib/stats";
import { BandChart } from "../charts/band-chart";
import { ChartCard, DataTable } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { histogramOption, influenceOption } from "../charts/options";
import { Empty, Notice } from "../ui/feedback";
import { SobolBars } from "./sobol-bars";

type Theme = (typeof CHART_THEMES)["light"];

export function SensitivityView({ result, clock }: { result: SensitivityResult; clock: PlaybackClock }) {
  const theme = CHART_THEMES[useThemeName()];
  const labels = useMemo(() => createLabelLookup(result.variables), [result.variables]);
  const outputs = Object.keys(result.bands);
  return (
    <>
      <p className="max-w-[75ch]">
        {plural(result.runs, "run")} varying{" "}
        {Object.keys(result.samples.parameters).map((name) => labels(name).label).join(", ")}.
      </p>
      {result.failed_runs > 0 && (
        <Notice tone="warn">{plural(result.failed_runs, "run")} failed and are left out of the figures below.</Notice>
      )}
      {outputs.length === 0 && <Empty title="The analysis has no outputs" />}
      {outputs.map((name) => {
        const { label, unit } = labels(name);
        return (
          <section key={name} aria-label={label} className="flex flex-col gap-3">
            <h2>{label}</h2>
            <div className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-2 2xl:grid-cols-[2fr_1fr_1fr]">
              <div className="min-w-0 lg:max-2xl:col-span-2">
                <BandChart of="runs" band={result.bands[name]!} time={result.time} label={label} unit={unit} clock={clock} theme={theme} />
              </div>
              <Finals values={result.samples.finals[name] ?? []} label={label} unit={unit} theme={theme} />
              {result.sobol?.[name] ? (
                <SobolBars shares={result.sobol[name]} labels={labels} theme={theme} />
              ) : <Influence
                rows={Object.entries(result.influence[name] ?? {})
                  .map(([parameter, value]) => ({ name: labels(parameter).label, value }))
                  .sort((a, b) => Math.abs(b.value) - Math.abs(a.value))}
                theme={theme}
              />}
            </div>
          </section>
        );
      })}
    </>
  );
}

function Finals({ values, label, unit, theme }: { values: number[]; label: string; unit: string; theme: Theme }) {
  const bins = useMemo(() => histogram(values), [values]);
  const axis = unit ? `Final value (${unit})` : "Final value";
  const option = useMemo(() => histogramOption(bins, axis, theme), [bins, axis, theme]);
  return (
    <ChartCard
      title="Final values"
      unit="runs"
      table={() => (
        <DataTable
          caption={`Distribution of the final value of ${label}`}
          columns={["Range", "Runs"]}
          rows={bins.map((bin) => [`${formatNumber(bin.from)} to ${formatNumber(bin.to)}`, String(bin.count)])}
        />
      )}
    >
      <EChart option={option} label={`Histogram of the final value of ${label}`} className="h-72" />
    </ChartCard>
  );
}

function Influence({ rows, theme }: { rows: { name: string; value: number }[]; theme: Theme }) {
  const option = useMemo(() => influenceOption(rows, theme), [rows, theme]);
  return (
    <ChartCard
      title="What drives it"
      table={() => (
        <DataTable
          caption="Influence of the varied constants"
          columns={["Constant", "Rank correlation"]}
          rows={rows.map((row) => [row.name, formatNumber(row.value, 2)])}
        />
      )}
    >
      <EChart
        option={option}
        label={rows.map((row) => `${row.name}: ${formatNumber(row.value, 2)}`).join(", ")}
        className="min-h-40"
        height={rows.length * 46 + 50}
      />
    </ChartCard>
  );
}
