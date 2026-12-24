"use client";

import { CircleCheck, CircleX } from "lucide-react";
import { useMemo, useState } from "react";
import type { LiveRequest, Run, TestOutcome, TestResult, TimeOverrides } from "@/lib/api";
import { readTests, type ModelTest } from "@/lib/definition";
import { calendarOf, timeText, type Calendar } from "@/lib/dates";
import { namesIn } from "@/lib/expression";
import { formatNumber, plural } from "@/lib/format";
import { createLabelLookup } from "@/lib/names";
import { chartsOf, groupByUnit, planPanels, type PanelSpec } from "@/lib/panels";
import { useLive, useModel, useRunSource } from "@/lib/queries";
import { ResultCalendar } from "../charts/calendar";
import { LiveChart } from "../charts/live-chart";
import { Button } from "../ui/button";
import { ErrorNotice, Loading, Notice } from "../ui/feedback";

/** Results of the tests of a model; a failed one can be looked at, at the moment it went wrong. */
export function TestView({ run, result }: { run: Run; result: TestResult }) {
  const [opened, setOpened] = useState<string | null>(null);
  const own = useOwnTests(run);
  const calendar = useMemo(() => calendarOf(result.time), [result.time]);
  const ordered = [...result.tests].sort((a, b) => Number(a.passed) - Number(b.passed));
  return (
    <div className="flex w-full max-w-5xl flex-col gap-4">
      <p className={`text-2xl font-bold ${result.failed > 0 ? "text-bad" : "text-good"}`} role="status">
        {result.failed === 0
          ? `All ${result.passed} tests passed`
          : `${plural(result.failed, "test")} of ${result.passed + result.failed} failed`}
      </p>
      <ul className="divide-y divide-line rounded-lg border border-line bg-panel">
        {ordered.map((test) => {
          const definition = own?.get(test.name);
          const open = opened === test.name;
          return (
            <li key={test.name} className="flex flex-col gap-3 p-4">
              <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
                {test.passed ? (
                  <CircleCheck aria-label="Passed" className="mt-0.5 size-5 shrink-0 text-good" />
                ) : (
                  <CircleX aria-label="Failed" className="mt-0.5 size-5 shrink-0 text-bad" />
                )}
                <div className="min-w-0 flex-1">
                  <h2 className="text-base">{test.title || test.name}</h2>
                  {definition && <p className="font-mono text-[0.8125rem] text-muted wrap-anywhere">{definition.check}</p>}
                  {test.message && <p className="text-sm wrap-anywhere">{test.message}</p>}
                  {test.automatic && <p className="text-sm text-muted">Checked for every model</p>}
                </div>
                {test.time !== null && (
                  <Button size="sm" aria-expanded={open} onClick={() => setOpened(open ? null : test.name)}>
                    {open ? "Hide" : calendar ? `Show ${timeText(test.time, "", calendar)}` : `Show time ${formatNumber(test.time)}`}
                  </Button>
                )}
              </div>
              {open && test.time !== null && <Moment run={run} test={test} definition={definition} calendar={calendar} />}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** Definitions of the tests, if the model still has the text that was tested. */
function useOwnTests(run: Run): Map<string, ModelTest> | null {
  const model = useModel(run.model_id);
  const source = useRunSource(run.id);
  return useMemo(() => {
    if (!model.data || !source.data || model.data.source !== source.data.source) return null;
    return new Map(readTests(model.data.definition).map((test) => [test.name, test]));
  }, [model.data, source.data]);
}

/** A test result has no curves, so the tested model is simulated again with the settings of the test. */
function Moment({
  run,
  test,
  definition,
  calendar,
}: {
  run: Run;
  test: TestOutcome;
  definition: ModelTest | undefined;
  calendar: Calendar | null;
}) {
  const source = useRunSource(run.id);
  const request = useMemo<LiveRequest | null>(() => {
    if (!source.data) return null;
    const overrides = { ...(run.request.overrides as Record<string, number> | null | undefined), ...definition?.overrides };
    const time = run.request.time as TimeOverrides | null | undefined;
    return {
      ...source.data,
      ...(definition?.scenario ? { scenarios: [definition.scenario] } : {}),
      ...(Object.keys(overrides).length > 0 ? { overrides } : {}),
      ...(time ? { time } : {}),
      max_points: 800,
    };
  }, [source.data, run.request, definition]);
  const live = useLive(request);
  const result = live.data?.result;
  const panels = useMemo(() => {
    if (!result) return [];
    const labels = createLabelLookup(result.variables);
    const dataset = result.datasets.at(-1)!;
    const checked = definition ? namesIn(definition.check).map((name) => name.replace(".", "_")) : [];
    const named = checked.filter((name) => Object.keys(dataset.series).some((id) => id === name || id.startsWith(`${name}[`)));
    const specs: PanelSpec[] =
      named.length > 0
        ? groupByUnit(named, labels).map(({ names }) => ({
            id: null,
            title: names.map((name) => labels(name).label).join(", "),
            kind: "line",
            x: "time",
            y: names,
          }))
        : chartsOf(result);
    return specs.flatMap((spec) => planPanels(spec, [dataset], new Set([dataset.name]), labels));
  }, [result, definition]);
  const marks = useMemo(() => (test.time === null ? [] : [test.time]), [test.time]);

  if (source.isError || live.isError) return <ErrorNotice title="The curves could not be computed" error={source.error ?? live.error} />;
  if (!result) return <Loading what="curves" />;
  return (
    <ResultCalendar time={result.time}>
      {test.automatic && (
        <Notice tone="info">These are the curves of the unchanged model. The check itself also ran it with other settings.</Notice>
      )}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4 md:grid-cols-2">
        {panels.map((panel) => (
          <LiveChart key={panel.id + panel.title} panel={panel} times={result.time.values} timeUnit={result.time.unit} marks={marks} at={test.time!} />
        ))}
      </div>
      <p className="text-sm text-muted">The dashed line marks {calendar ? "" : "time "}{timeText(test.time!, "", calendar)}. The legend shows the values at that time.</p>
    </ResultCalendar>
  );
}
