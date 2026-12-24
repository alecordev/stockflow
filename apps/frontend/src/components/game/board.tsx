"use client";

import { useMemo } from "react";
import type { SimulateResult } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { Game } from "@/lib/game";
import { baseName, createLabelLookup, expandNames } from "@/lib/names";
import { planPanels } from "@/lib/panels";
import { locate, sample } from "@/lib/playback";
import { ruleSpans } from "@/lib/rules";
import { LiveChart } from "../charts/live-chart";

/** Large numbers and charts of a game up to now; the time axis always shows the whole horizon. */
export function Board({
  result,
  game,
  charts,
  numbers,
}: {
  result: SimulateResult;
  game: Game;
  charts: readonly string[];
  numbers: readonly string[];
}) {
  const labels = useMemo(() => createLabelLookup(result.variables), [result.variables]);
  const dataset = useMemo(() => {
    const last = result.datasets.at(-1)!;
    // Nothing after "now" may show: before the first turn the server had to simulate one step.
    const count = locate(result.time.values, game.now).index + 1;
    const cut = Object.fromEntries(Object.entries(last.series).map(([id, values]) => [id, values.slice(0, count)]));
    return { ...last, series: cut, times: result.time.values.slice(0, count) };
  }, [result, game.now]);
  const available = Object.keys(dataset.series);
  // Rules that are active now; what comes later stays unknown to the players.
  const spans = useMemo(
    () => ruleSpans({ ...result, time: { ...result.time, values: dataset.times } }, dataset),
    [result, dataset],
  );
  const before = game.turns.at(-1) ?? null;
  const window = useMemo(() => ({ from: game.start, to: game.stop }), [game.start, game.stop]);
  const marks = useMemo(() => game.moves.map((move) => move.time).filter((time) => time > game.start), [game.moves, game.start]);
  const panels = useMemo(
    () =>
      charts.flatMap((id) => {
        // A whole number is the place of a chart in the model.
        const chart = /^\d+$/.test(id) ? result.charts[Number(id)] : undefined;
        if (chart) return planPanels({ ...chart, id }, [dataset], new Set([dataset.name]), labels);
        const names = expandNames([id], Object.keys(dataset.series));
        const title = labels(names[0] ?? id).label.replace(/ \[.*$/, "");
        const spec = { id, title: names.length > 1 ? title : labels(id).label, kind: "line" as const, x: "time", y: names };
        return planPanels(spec, [dataset], new Set([dataset.name]), labels);
      }),
    [charts, dataset, labels, result.charts],
  );

  return (
    <div className="flex flex-col gap-4">
      {numbers.length > 0 && (
        <dl className="grid grid-cols-2 gap-3 md:grid-cols-[repeat(auto-fit,minmax(11rem,1fr))]">
          {expandNames(numbers, available).map((id) => {
            const { label, unit } = labels(id);
            const values = dataset.series[id]!;
            const value = values.at(-1) ?? null;
            const earlier = before === null ? null : sample(values, locate(dataset.times, before));
            const change = value === null || earlier === null ? null : value - earlier;
            return (
              <div key={id} className="flex min-w-0 flex-col rounded-lg border border-line bg-panel p-4">
                <dt className="text-sm text-muted">{label}</dt>
                <dd className="mt-1 text-3xl font-bold wrap-anywhere">
                  {formatNumber(value)} {unit && <span className="text-sm font-normal text-muted">{unit}</span>}
                </dd>
                {change !== null && (
                  <dd className="tabular mt-1 text-sm text-muted">
                    {change > 0 ? "+" : ""}
                    {formatNumber(change)} in the last turn
                  </dd>
                )}
              </div>
            );
          })}
        </dl>
      )}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 xl:grid-cols-2">
        {panels.map((panel) => (
          <LiveChart
            key={`${baseName(panel.id)}:${panel.title}`}
            panel={panel}
            times={dataset.times}
            timeUnit={result.time.unit}
            window={window}
            marks={marks}
            spans={spans}
          />
        ))}
      </div>
      {marks.length > 0 && panels.length > 0 && <p className="text-sm text-muted">Dashed lines mark your decisions.</p>}
      {charts.length + numbers.length === 0 && <p className="text-muted">Choose under Dashboard what to show.</p>}
    </div>
  );
}
