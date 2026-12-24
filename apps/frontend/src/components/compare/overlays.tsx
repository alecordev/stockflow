"use client";

import { useMemo, useState } from "react";
import { CHART_THEMES } from "@/lib/chart-theme";
import { finalRows, sharedVariables, type Compared } from "@/lib/compare";
import { timeCell, timeHeading } from "@/lib/dates";
import { formatChange, formatNumber, plural } from "@/lib/format";
import { useThemeName } from "@/lib/hooks";
import { locate, sample } from "@/lib/playback";
import { useCalendar } from "../charts/calendar";
import { ChartCard, DataTable, sampleRows } from "../charts/chart-card";
import { EChart } from "../charts/echart";
import { Legend } from "../charts/legend";
import { overlayOption, type OverlaySeries } from "../charts/options";
import { Empty, Notice } from "../ui/feedback";
import { MultiPicker } from "../ui/multi-picker";

const FIRST_CHARTS = 4;

/** One chart for each shared variable, with one line for each run. */
export function Overlays({
  runs,
  chosen,
  onChoose,
}: {
  runs: readonly Compared[];
  chosen: readonly string[];
  onChoose: (variables: string[]) => void;
}) {
  const { shared, conflicting } = useMemo(() => sharedVariables(runs), [runs]);
  const { labels } = runs[0]!;
  const known = chosen.filter((id) => shared.includes(id));
  // Without a choice: what differs most between the runs, because that is what a reader looks for.
  const shown = useMemo(() => (known.length > 0 ? known : mostDifferent(runs, shared)), [known, runs, shared]);
  if (shared.length === 0) {
    return (
      <Empty title="These runs share no variables">
        <p className="text-muted">Only variables with the same name and unit can be drawn on one chart.</p>
      </Empty>
    );
  }
  return (
    <>
      {conflicting.length > 0 && (
        <Notice tone="info">
          Left out, because their units differ between the runs: {conflicting.map((id) => labels(id).label).join(", ")}.
        </Notice>
      )}
      <div className="grid grid-cols-[minmax(0,1fr)] items-start gap-5 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <section aria-label="Variables" className="rounded-lg border border-line bg-panel p-4">
          <MultiPicker
            label={`Charts, from ${plural(shared.length, "shared variable")}`}
            options={shared.map((id) => ({ id, label: labels(id).label }))}
            value={shown}
            onChange={(next) => onChoose([...next])}
          />
        </section>
        <div className="grid grid-cols-[minmax(0,1fr)] gap-4 xl:grid-cols-2">
          {shown.map((id) => (
            <Overlay key={id} id={id} runs={runs} />
          ))}
        </div>
      </div>
      <Differences runs={runs} ids={shared} />
    </>
  );
}

function mostDifferent(runs: readonly Compared[], ids: readonly string[]): string[] {
  const spread = (id: string) => {
    const [row] = finalRows(runs, [id]);
    return Math.max(...row!.shares.map((share) => Math.abs(share ?? 0)));
  };
  return [...ids].sort((a, b) => spread(b) - spread(a)).slice(0, FIRST_CHARTS);
}

function Overlay({ id, runs }: { id: string; runs: readonly Compared[] }) {
  const theme = CHART_THEMES[useThemeName()];
  const calendar = useCalendar();
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const { label, unit } = runs[0]!.labels(id);
  const series = useMemo<OverlaySeries[]>(
    () =>
      runs.map((run) => ({ key: String(run.slot), name: run.name, slot: run.slot, times: run.times, values: run.dataset.series[id] ?? [] })),
    [runs, id],
  );
  const [first] = runs;
  const option = useMemo(() => overlayOption(series, hidden, first!.timeUnit, theme, calendar), [series, hidden, first, theme, calendar]);
  const toggle = (key: string) => {
    const next = new Set(hidden);
    if (!next.delete(key) && next.size < series.length - 1) next.add(key);
    setHidden(next);
  };
  return (
    <ChartCard
      title={label}
      unit={unit}
      table={() => (
        <DataTable
          caption={label}
          columns={[timeHeading("", calendar), ...series.map((item) => item.name)]}
          rows={sampleRows(first!.times.length).map((row) => {
            const time = first!.times[row]!;
            return [
              timeCell(time, calendar),
              ...series.map((item) => formatNumber(time > item.times.at(-1)! ? null : sample(item.values, locate(item.times, time)))),
            ];
          })}
        />
      )}
    >
      <Legend
        series={series}
        kind="line"
        hidden={hidden}
        theme={theme}
        onToggle={toggle}
        registerValue={(key, element) => {
          if (element) element.textContent = formatNumber(series.find((item) => item.key === key)?.values.at(-1));
        }}
      />
      <EChart option={option} label={`${label} in ${runs.length} runs over time`} />
    </ChartCard>
  );
}

function Differences({ runs, ids }: { runs: readonly Compared[]; ids: readonly string[] }) {
  const { labels } = runs[0]!;
  const letter = (run: Compared) => run.name.slice(0, 1);
  const signed = (value: number | null) => (value === null ? formatNumber(null) : `${value > 0 ? "+" : ""}${formatNumber(value)}`);
  const others = runs.slice(1);
  return (
    <section aria-labelledby="differences" className="flex flex-col gap-3 rounded-lg border border-line bg-panel p-4">
      <h2 id="differences">Final values</h2>
      <DataTable
        caption="Final values and their differences"
        className="max-h-[32rem]"
        columns={[
          "Variable",
          ...runs.map((run) => `${letter(run)}, end`),
          ...others.flatMap((run) => [`${letter(run)} − ${letter(runs[0]!)}`, "in %"]),
        ]}
        rows={finalRows(runs, ids).map(({ id, finals, changes, shares }) => {
          const { label, unit } = labels(id);
          return [
            unit ? `${label} (${unit})` : label,
            ...finals.map((value) => formatNumber(value)),
            ...others.flatMap((_, index) => {
              const share = shares[index + 1] ?? null;
              return [signed(changes[index + 1] ?? null), share === null ? "–" : formatChange(share)];
            }),
          ];
        })}
      />
    </section>
  );
}
