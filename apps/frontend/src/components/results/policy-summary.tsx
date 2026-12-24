"use client";

import { useCallback, useMemo, useState } from "react";
import type { PolicyResult, Run } from "@/lib/api";
import { CHART_THEMES } from "@/lib/chart-theme";
import { formatNumber, plural } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { createLabelLookup } from "@/lib/names";
import { objectiveName } from "@/lib/policy";
import { ChartCard, DataTable } from "../charts/chart-card";
import { EChart, type ECharts } from "../charts/echart";
import { tradeoffOption } from "../charts/options";
import { Empty, Notice } from "../ui/feedback";
import { ParallelAxes } from "./parallel-axes";
import { UseValues } from "./use-values";

const MEASURES: Record<string, string> = { mean: "average future", worst: "worst future", p10: "value that 90% of futures beat" };

/** The best compromises between several goals; picking one shows what it takes. */
export function PolicySummary({ run, result }: { run: Run; result: PolicyResult }) {
  const labels = useMemo(() => createLabelLookup(result.variables), [result.variables]);
  const names = useMemo(
    () => result.objectives.map((objective) => objectiveName(objective, (id) => labels(id).label)),
    [result.objectives, labels],
  );
  const [selected, setSelected] = useState(() => Math.min(Math.max(result.balanced, 0), Math.max(result.front.length - 1, 0)));
  const point = result.front[selected];
  if (!point) return <Empty title="The search found no policy" />;
  const before = result.datasets.find((dataset) => dataset.name === "base")?.parameters ?? {};
  const describe = (index: number) => (index === result.balanced ? `Policy ${index + 1}, balanced` : `Policy ${index + 1}`);
  const single = result.objectives.length === 1;

  return (
    <>
      {!result.feasible && (
        <Notice tone="warn">
          <p className="font-semibold">No policy respects all limits</p>
          <p>These come closest. Relax a limit, or allow the constants a wider range.</p>
        </Notice>
      )}
      <p className="max-w-[75ch]">
        {single
          ? `The best policy for ${names[0]}.`
          : `${plural(result.front.length, "policy", "policies")} among which none is better in every goal: a gain in one costs something in another.`}
        {result.futures > 1 && ` Each is judged by the ${MEASURES[result.measure] ?? result.measure} of ${result.futures}.`}
      </p>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[minmax(0,6fr)_minmax(0,5fr)]">
        {!single && (
          <Tradeoffs result={result} names={names} selected={selected} onSelect={setSelected} describe={describe} />
        )}
        <section aria-labelledby="chosen" className="flex min-w-0 flex-col gap-4 rounded-lg border border-line bg-panel p-4">
          <h2 id="chosen">{describe(selected)}</h2>
          <DataTable
            caption="What the policy sets"
            className="max-h-64"
            columns={["Constant", "Now", "Policy"]}
            rows={Object.entries(point.parameters).map(([id, value]) => {
              const { label, unit } = labels(id);
              return [unit ? `${label} (${unit})` : label, formatNumber(before[id]), formatNumber(value)];
            })}
          />
          <DataTable
            caption="What the policy achieves"
            className="max-h-64"
            columns={["Goal", "Now", "Policy"]}
            rows={result.objectives.map((objective, index) => [
              `${names[index]} (${objective.goal})`,
              formatNumber(result.baseline[index]),
              formatNumber(point.objectives[index]),
            ])}
          />
          <UseValues run={run} values={point.parameters} name={describe(selected)} />
        </section>
      </div>
      {result.front.length > 1 && (
        <PolicyTable result={result} names={names} selected={selected} onSelect={setSelected} describe={describe} />
      )}
    </>
  );
}

type Selection = {
  result: PolicyResult;
  names: readonly string[];
  selected: number;
  onSelect: (index: number) => void;
  describe: (index: number) => string;
};

function Tradeoffs(props: Selection) {
  const { result, names, selected, onSelect, describe } = props;
  const theme = CHART_THEMES[useThemeName()];
  const flat = result.objectives.length === 2;
  const option = useMemo(() => {
    const point = (values: readonly number[]) => ({ x: values[0]!, y: values[1]! });
    return tradeoffOption(
      {
        points: result.front.map((item) => point(item.objectives)),
        present: point(result.baseline),
        selected,
        names: [names[0]!, names[1] ?? ""],
        describe: (index) => `Policy ${index + 1}`,
      },
      theme,
    );
  }, [result, names, selected, theme]);
  const onReady = useCallback(
    (chart: ECharts) => {
      const pick = (event: { seriesId?: string; dataIndex: number }) => {
        if (event.seriesId === "front") onSelect(event.dataIndex);
      };
      chart.on("click", pick as (event: unknown) => void);
      return () => {
        if (!chart.isDisposed()) chart.off("click", pick as (event: unknown) => void);
      };
    },
    [onSelect],
  );
  return (
    <ChartCard
      title="Trade-offs"
      unit={flat ? names[1] : undefined}
      table={() => (
        <DataTable
          caption="Trade-offs between the goals"
          columns={["Policy", ...names]}
          rows={[
            ["Present", ...result.baseline.map((value) => formatNumber(value))],
            ...result.front.map((point, index) => [describe(index), ...point.objectives.map((value) => formatNumber(value))]),
          ]}
        />
      )}
    >
      <ul className="flex flex-wrap gap-x-4 text-sm text-muted">
        <li className="flex items-center gap-2">
          <span aria-hidden className={flat ? "size-2.5 rounded-full" : "h-0.5 w-4"} style={{ background: theme.series[0] }} />
          Best compromises
        </li>
        <li className="flex items-center gap-2">
          {flat ? (
            <span aria-hidden className="size-2.5 rotate-45 border-2 border-ink" />
          ) : (
            <span aria-hidden className="w-4 border-t-2 border-dashed border-ink" />
          )}
          Present policy
        </li>
      </ul>
      {flat ? (
        <EChart
          option={option}
          onReady={onReady}
          className="h-80"
          label={`${names[1]} against ${names[0]} for each policy. The table below lists and selects them.`}
        />
      ) : (
        <ParallelAxes result={result} names={names} selected={selected} onSelect={onSelect} color={theme.series[0]!} />
      )}
      <p className="text-sm text-muted">Press a {flat ? "point" : "line"} to see what the policy takes.</p>
    </ChartCard>
  );
}

/** All policies as a list, which also selects them with the keyboard. */
function PolicyTable({ result, names, selected, onSelect, describe }: Selection) {
  return (
    <details className="rounded-lg border border-line bg-panel p-4">
      <summary className="font-semibold">All {result.front.length} policies</summary>
      <div className="mt-3 max-h-96 overflow-auto">
        <table className="w-full text-sm">
          <caption className="sr-only">All policies; choose one to see its constants</caption>
          <thead className="sticky top-0 z-10 bg-panel">
            <tr>
              {["Policy", ...names].map((name, index) => (
                <th key={index} scope="col" className={`border-b border-line-strong px-2 py-1.5 ${index === 0 ? "text-left" : "text-right"}`}>
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular">
            {result.front.map((point, index) => (
              <tr key={index} className={`border-b border-line last:border-0 ${index === selected ? "bg-water-fill" : ""}`}>
                <th scope="row" className="px-2 py-1 text-left font-normal">
                  <label className="flex items-center gap-2">
                    <input type="radio" name="policy" className="accent-ink" checked={index === selected} onChange={() => onSelect(index)} />
                    {describe(index)}
                  </label>
                </th>
                {point.objectives.map((value, at) => (
                  <td key={at} className="px-2 py-1 text-right">
                    {formatNumber(value)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
