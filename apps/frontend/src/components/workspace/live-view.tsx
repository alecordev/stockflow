"use client";

import { useMemo, useState } from "react";
import { isTooLarge, type LiveRequest, type ModelDetail, type SimulateResult } from "@/lib/api";
import type { Scenario } from "@/lib/definition";
import { formatDuration } from "@/lib/format";
import { useDebounced } from "@/lib/hooks";
import { createLabelLookup } from "@/lib/names";
import { chartsOf, planPanels } from "@/lib/panels";
import { useCreateRun, useLive } from "@/lib/queries";
import { ruleSpans } from "@/lib/rules";
import { commonRequest, simulationRequest, type RunSettings } from "@/lib/run-settings";
import { ResultCalendar } from "../charts/calendar";
import { LiveChart } from "../charts/live-chart";
import { Button } from "../ui/button";
import { ErrorNotice, Loading, Notice } from "../ui/feedback";

/** After this pause a curve counts as settled and becomes the comparison for the next change. */
const SETTLED = 900;

type Trail = { shown: SimulateResult; reference: SimulateResult | null; since: number };

/** Charts that follow the sliders of the run settings. Nothing is stored. */
export function LiveView({
  model,
  settings,
  scenarios,
  onOpen,
}: {
  model: ModelDetail;
  settings: RunSettings;
  scenarios: readonly Scenario[];
  onOpen: (href: string, what: string) => void;
}) {
  const create = useCreateRun();
  const request = useMemo<LiveRequest>(() => {
    // Runs without a stored record have no seed field; the model's own seed applies.
    const { overrides, time } = commonRequest(settings);
    const { source, format } = model;
    return { source, format, scenarios: [...settings.scenarios], ...(overrides ? { overrides } : {}), ...(time ? { time } : {}), max_points: 600 };
  }, [model, settings]);
  const live = useLive(useDebounced(request, 70));

  // The faint curve is the last one that stood still before the current change.
  const [trail, setTrail] = useState<Trail | null>(null);
  const answer = live.data;
  if (answer && answer.result !== trail?.shown && !live.isPlaceholderData) {
    const now = live.dataUpdatedAt;
    const settled = trail !== null && now - trail.since > SETTLED;
    setTrail({ shown: answer.result, reference: settled ? trail.shown : (trail?.reference ?? null), since: now });
  }

  const plan = useMemo(() => (trail ? panelsOf(trail.shown) : []), [trail]);
  const ghosts = useMemo(
    () => new Map(trail?.reference ? panelsOf(trail.reference).map((panel) => [panel.id, panel]) : []),
    [trail],
  );
  const spans = useMemo(() => (trail ? ruleSpans(trail.shown, trail.shown.datasets.at(-1)) : []), [trail]);
  const tooLarge = isTooLarge(live.error);
  const startRun = () =>
    create.mutate(simulationRequest(model.id, settings, scenarios), {
      onSuccess: (run) => onOpen(`/runs/${encodeURIComponent(run.id)}`, "The run has started."),
    });

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto p-4 max-lg:sticky max-lg:top-0 max-lg:z-10 max-lg:max-h-[52dvh] max-lg:border-b max-lg:border-line max-lg:bg-plane sm:px-6">
      <p className="flex flex-wrap gap-x-4 text-sm text-muted">
        <span className="mr-auto">Move a constant to see its effect at once.{ghosts.size > 0 && " The faint line is the result before the last change."}</span>
        {answer && <span className="tabular">Answered in {formatDuration(answer.duration)}</span>}
      </p>
      {live.isError && tooLarge && (
        <Notice tone="info">
          <p className="font-semibold">This model is too large to follow the sliders</p>
          <Button size="sm" className="mt-3" disabled={create.isPending} onClick={startRun}>
            {create.isPending ? "Starting" : "Run simulation instead"}
          </Button>
        </Notice>
      )}
      {live.isError && !tooLarge && <ErrorNotice title="The model does not run with these values" error={live.error} />}
      {create.isError && <ErrorNotice title="The run was not started" error={create.error} />}
      {!trail && !live.isError && <Loading what="live results" />}
      {trail && (
        <ResultCalendar time={trail.shown.time}>
          <div className={`grid grid-cols-[minmax(0,1fr)] gap-4 xl:grid-cols-2 ${live.isError ? "opacity-50" : ""}`}>
            {plan.map((panel) => {
              const ghost = ghosts.get(panel.id);
              return (
                <LiveChart
                  key={panel.id}
                  panel={panel}
                  times={trail.shown.time.values}
                  timeUnit={trail.shown.time.unit}
                  spans={spans}
                  ghost={ghost && trail.reference ? { panel: ghost, times: trail.reference.time.values } : null}
                />
              );
            })}
          </div>
        </ResultCalendar>
      )}
    </div>
  );
}

function panelsOf(result: SimulateResult) {
  const labels = createLabelLookup(result.variables);
  // With changed constants the plain base run is left out: the faint curve is the comparison.
  const custom = result.datasets.find((dataset) => dataset.name === "custom");
  const [first] = result.datasets;
  const datasets = custom && result.datasets.length === 2 && first?.name === "base" ? [custom] : result.datasets;
  const visible = new Set(datasets.map((dataset) => dataset.name));
  return chartsOf(result).flatMap((spec) => planPanels(spec, datasets, visible, labels));
}
