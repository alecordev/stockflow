"use client";

import { Plus, X } from "lucide-react";
import dynamic from "next/dynamic";
import { useRouter, useSearchParams } from "next/navigation";
import { useMemo } from "react";
import type { Run } from "@/lib/api";
import {
  comparable,
  comparedNames,
  datasetsOf,
  LETTERS,
  MAX_COMPARED,
  pickDataset,
  readComparison,
  sharedCalendar,
  writeComparison,
  type Compared,
  type Comparison,
} from "@/lib/compare";
import { CHART_THEMES } from "@/lib/chart-theme";
import { calendarOf } from "@/lib/dates";
import { formatRelativeTime } from "@/lib/format";
import { useNow, useThemeName } from "@/lib/hooks";
import { createLabelLookup } from "@/lib/names";
import { useManyResults, useManyRuns, useRuns } from "@/lib/queries";
import { runName } from "../runs/run-status";
import { CalendarProvider } from "../charts/calendar";
import { Button } from "../ui/button";
import { Empty, LoadError, Loading, Notice } from "../ui/feedback";
import { Field, Select } from "../ui/field";

const Overlays = dynamic(() => import("./overlays").then((module) => module.Overlays), {
  ssr: false,
  loading: () => <Loading what="charts" />,
});

export function ComparePage() {
  const query = useSearchParams();
  const router = useRouter();
  const comparison = useMemo(() => readComparison(new URLSearchParams(query)), [query]);
  const change = (next: Comparison) => router.replace(`/compare?${writeComparison(next)}`, { scroll: false });
  // A run can stand in the list twice, with two of its scenarios.
  const ids = [...new Set(comparison.runs.map((run) => run.id))];
  const runQueries = useManyRuns(ids);
  const resultQueries = useManyResults(ids);
  const runs = comparison.runs.map((run) => runQueries[ids.indexOf(run.id)]);
  const results = comparison.runs.map((run) => resultQueries[ids.indexOf(run.id)]);
  const now = useNow();
  const theme = CHART_THEMES[useThemeName()];

  const found = comparison.runs.flatMap<Compared & { model: string }>(({ id, dataset: wanted }, slot) => {
    const run = runs[slot]?.data;
    const result = results[slot]?.data;
    const dataset = result && pickDataset(result, wanted);
    if (!run || !result || !dataset) return [];
    return {
      runId: id,
      name: "",
      model: run.model_title,
      slot,
      timeUnit: result.time.unit,
      times: result.time.values,
      calendar: calendarOf(result.time),
      dataset,
      labels: createLabelLookup(result.variables),
    };
  });
  const loading = runQueries.some((run) => run.isPending) || resultQueries.some((result) => result.isPending);
  const names = comparedNames(found.map(({ model, slot, dataset }) => ({ model, slot, title: dataset.title })));
  const compared: Compared[] = found.map((run, index) => ({ ...run, name: names[index]! }));
  const { calendar, differ } = sharedCalendar(compared);

  return (
    <div className="mx-auto flex w-full max-w-7xl flex-col gap-5 px-4 py-6 sm:px-6 sm:py-8">
      <h1>Compare runs</h1>
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {comparison.runs.map(({ id, dataset: wanted }, slot) => {
          const run = runs[slot]?.data;
          const result = results[slot]?.data;
          const failure = runs[slot]?.error ?? results[slot]?.error;
          const datasets = result ? datasetsOf(result) : [];
          return (
            <li key={`${id}:${wanted}`} className="flex min-w-0 flex-col gap-2 rounded-lg border border-line bg-panel p-3">
              <div className="flex items-start gap-2.5">
                <span aria-hidden className="mt-2 h-1 w-4 shrink-0 rounded-full" style={{ background: theme.series[slot] }} />
                <div className="min-w-0 flex-1 text-sm">
                  <p className="font-semibold wrap-anywhere">
                    {LETTERS[slot]}: {run?.model_title ?? "Loading"}
                  </p>
                  {run && (
                    <p className="text-muted">
                      {runName(run)}, {formatRelativeTime(run.created_at, now)}
                    </p>
                  )}
                </div>
                <Button
                  variant="quiet"
                  size="icon"
                  className="!size-7"
                  aria-label={`Remove run ${LETTERS[slot]}`}
                  title="Remove"
                  onClick={() => change({ ...comparison, runs: comparison.runs.filter((_, index) => index !== slot) })}
                >
                  <X aria-hidden className="size-4" />
                </Button>
              </div>
              {failure && <p className="text-sm text-bad">{failure.message}</p>}
              {result && datasets.length === 0 && <p className="text-sm text-bad">This kind of run has no curves to compare.</p>}
              {result && datasets.length > 1 && (
                <Field label="Scenario">
                  <Select
                    value={pickDataset(result, wanted)?.name}
                    onChange={(event) =>
                      change({
                        ...comparison,
                        runs: comparison.runs.map((item, index) => (index === slot ? { id, dataset: event.target.value } : item)),
                      })
                    }
                  >
                    {datasets.map((dataset) => (
                      <option key={dataset.name} value={dataset.name}>
                        {dataset.title}
                      </option>
                    ))}
                  </Select>
                </Field>
              )}
            </li>
          );
        })}
        {comparison.runs.length < MAX_COMPARED && (
          <li className="rounded-lg border border-dashed border-line-strong p-3">
            <AddRun now={now} onAdd={(id) => change({ ...comparison, runs: [...comparison.runs, { id }] })} />
          </li>
        )}
      </ul>
      {loading && <Loading what="results" />}
      {!loading && compared.length < 2 && (
        <Empty title="Choose at least two runs">
          <p className="text-muted">The same run can be added twice, to compare two of its scenarios.</p>
        </Empty>
      )}
      {compared.length >= 2 && new Set(compared.map((run) => run.timeUnit)).size > 1 && (
        <Notice tone="warn">
          These runs measure time in different units ({[...new Set(compared.map((run) => run.timeUnit || "none"))].join(", ")}). The
          charts put equal numbers above each other.
        </Notice>
      )}
      {compared.length >= 2 && differ && (
        <Notice tone="warn">
          These runs do not start from the same calendar date. The charts show time in numbers and put equal numbers above each other.
        </Notice>
      )}
      {compared.length >= 2 && (
        <CalendarProvider calendar={calendar}>
          <Overlays runs={compared} chosen={comparison.variables} onChoose={(variables) => change({ ...comparison, variables })} />
        </CalendarProvider>
      )}
    </div>
  );
}

function AddRun({ now, onAdd }: { now: number; onAdd: (id: string) => void }) {
  const runs = useRuns();
  if (runs.isError) return <LoadError what="the runs" error={runs.error} onRetry={() => void runs.refetch()} />;
  const usable = runs.data?.filter(comparable) ?? [];
  const describe = (run: Run) => `${run.model_title}, ${runName(run)}, ${formatRelativeTime(run.created_at, now)}`;
  return (
    <label className="flex flex-col gap-2 text-sm">
      <span className="flex items-center gap-1.5 font-semibold">
        <Plus aria-hidden className="size-4" /> Add a run
      </span>
      <Select value="" disabled={usable.length === 0} onChange={(event) => onAdd(event.target.value)}>
        <option value="" disabled>
          {runs.isPending ? "Loading runs" : usable.length === 0 ? "No finished runs yet" : "Choose a run"}
        </option>
        {usable.map((run) => (
          <option key={run.id} value={run.id}>
            {describe(run)}
          </option>
        ))}
      </Select>
    </label>
  );
}
