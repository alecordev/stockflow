"use client";

import { useMemo, useState } from "react";
import type { Dataset, Run, SeriesResult } from "@/lib/api";
import { CHART_THEMES, MAX_SERIES } from "@/lib/chart-theme";
import { useThemeName } from "@/lib/hooks";
import { baseName, createLabelLookup } from "@/lib/names";
import { chartsOf, planPanels } from "@/lib/panels";
import type { PlaybackClock } from "@/lib/playback";
import { ruleSpans } from "@/lib/rules";
import { PanelChart } from "../charts/panel-chart";
import { MapView } from "../maps/map-view";
import { StoryCharts } from "../stories/add-to-story";
import { Segmented } from "../ui/segmented";
import { CauseTracer } from "./cause-tracer";
import { LoopDominance, type LoopEmphasis } from "./loop-dominance";
import { PlaybackDiagram } from "./playback-diagram";
import { SummaryTable } from "./summary-table";
import { VariableExplorer } from "./variable-explorer";

const TABS = [
  { value: "charts", label: "Charts" },
  { value: "why", label: "Loops and causes" },
] as const;

type Props = { run: Run; result: SeriesResult; clock: PlaybackClock };

/** Diagram, charts, explorer and table of runs that have one or more complete time series. */
export function TimeSeriesView({ run, result, clock }: Props) {
  const { datasets, time } = result;
  const [visible, setVisible] = useState<ReadonlySet<string>>(
    () => new Set(datasets.slice(0, MAX_SERIES).map((dataset) => dataset.name)),
  );
  const labels = useMemo(() => createLabelLookup(result.variables), [result.variables]);
  const panels = useMemo(
    () => chartsOf(result).flatMap((spec) => planPanels(spec, datasets, visible, labels)),
    [result, datasets, visible, labels],
  );
  const toggle = (name: string) => {
    const next = new Set(visible);
    if (!next.delete(name)) next.add(name);
    if (next.size > 0) setVisible(next);
  };
  const shown = datasets.filter((dataset) => visible.has(dataset.name));
  const [chosen, setChosen] = useState<string | null>(null);
  // Follow the last scenario by default: a custom or optimised run is listed after its baseline.
  const dataset = shown.find((item) => item.name === chosen) ?? shown.at(-1)!;
  const [selected, setSelected] = useState<string | null>(null);
  const [emphasis, setEmphasis] = useState<LoopEmphasis>(null);
  const [tab, setTab] = useState<"charts" | "why">("charts");
  const spans = useMemo(() => ruleSpans(result, dataset), [result, dataset]);
  const rules = [...new Set(spans.map((span) => span.name))];
  const chart = { times: time.values, timeUnit: time.unit, clock, runId: run.id, spans };
  const told = useMemo(() => ({ run, shown: [...visible], all: datasets.map((item) => item.name) }), [run, visible, datasets]);

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-5 xl:grid-cols-2">
      <div className="xl:sticky xl:top-4 xl:h-[calc(100dvh-15rem)]">
        <PlaybackDiagram
          run={run}
          times={time.values}
          datasets={shown}
          clock={clock}
          dataset={dataset}
          onShow={setChosen}
          selected={selected}
          onSelect={setSelected}
          emphasis={emphasis}
        />
      </div>
      <div className="flex min-w-0 flex-col gap-5">
        <div className="flex flex-wrap items-center gap-3">
          {result.kind === "simulate" && <Segmented label="Show" options={TABS} value={tab} onChange={setTab} />}
          {datasets.length > 1 && <DatasetPicker datasets={datasets} visible={visible} onToggle={toggle} />}
        </div>
        {tab === "charts" ? (
          <StoryCharts value={result.kind === "simulate" ? told : null}>
            {result.maps.map((map) => (
              <MapView
                key={map.id}
                map={map}
                times={time.values}
                datasets={datasets}
                shown={shown}
                dataset={dataset}
                clock={clock}
                labels={labels}
                onShow={setChosen}
              />
            ))}
            {rules.length > 0 && (
              <p className="text-sm text-muted">
                Shaded: when {rules.map((name) => `“${name}”`).join(" and ")} {rules.length > 1 ? "were" : "was"} active
                {shown.length > 1 && ` in ${dataset.title}, the scenario that the diagram shows`}.
              </p>
            )}
            <div className="grid grid-cols-[minmax(0,1fr)] gap-4 2xl:grid-cols-2">
              {panels.map((panel) => (
                <PanelChart key={panel.id} panel={panel} {...chart} />
              ))}
            </div>
            <VariableExplorer result={result} visible={visible} labels={labels} chart={chart} />
            <SummaryTable datasets={shown} labels={labels} />
          </StoryCharts>
        ) : (
          <>
            {shown.length > 1 && <p className="text-sm text-muted">Explains {dataset.title}, the scenario that the diagram shows.</p>}
            <LoopDominance run={run} dataset={dataset.name} labels={labels} clock={clock} onEmphasis={setEmphasis} />
            <CauseTracer
              key={dataset.name}
              run={run}
              result={result}
              dataset={dataset}
              labels={labels}
              onSelect={(id) => setSelected(baseName(id))}
            />
          </>
        )}
      </div>
    </div>
  );
}

function DatasetPicker({
  datasets,
  visible,
  onToggle,
}: {
  datasets: readonly Dataset[];
  visible: ReadonlySet<string>;
  onToggle: (name: string) => void;
}) {
  const theme = CHART_THEMES[useThemeName()];
  return (
    <div role="group" aria-label="Scenarios shown" className="flex flex-wrap gap-2">
      {datasets.slice(0, MAX_SERIES).map((dataset, slot) => {
        const on = visible.has(dataset.name);
        return (
          <label
            key={dataset.name}
            title={Object.entries(dataset.parameters).map(([id, value]) => `${id} = ${value}`).join("\n") || undefined}
            className={`flex h-9 items-center gap-2 rounded-full border bg-panel px-3.5 text-sm font-semibold has-focus-visible:outline-2 has-focus-visible:outline-dye ${on ? "border-line-strong" : "border-line text-muted line-through"}`}
          >
            <input type="checkbox" className="sr-only" checked={on} onChange={() => onToggle(dataset.name)} />
            <span aria-hidden className="h-1 w-4 rounded-full" style={{ background: on ? theme.series[slot] : "var(--line-strong)" }} />
            {dataset.title}
          </label>
        );
      })}
    </div>
  );
}
