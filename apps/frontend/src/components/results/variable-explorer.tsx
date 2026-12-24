"use client";

import { useMemo, useState } from "react";
import type { ChartKind, SeriesResult } from "@/lib/api";
import type { LabelLookup } from "@/lib/names";
import { groupByUnit, planPanels } from "@/lib/panels";
import type { PlaybackClock } from "@/lib/playback";
import { PanelChart } from "../charts/panel-chart";
import { KIND_NAMES } from "../diagram/glyphs";
import { Field, Select } from "../ui/field";
import { MultiPicker } from "../ui/multi-picker";

type Mode = ChartKind;

/** Builds charts from any variables of the run; variables with different units never share an axis. */
export function VariableExplorer({
  result,
  visible,
  labels,
  chart,
}: {
  result: SeriesResult;
  visible: ReadonlySet<string>;
  labels: LabelLookup;
  chart: { times: readonly number[]; timeUnit: string; clock: PlaybackClock; runId: string };
}) {
  const [picked, setPicked] = useState<readonly string[]>([]);
  const [mode, setMode] = useState<Mode>("line");
  const [across, setAcross] = useState("");
  const available = useMemo(() => Object.keys(result.datasets[0]?.series ?? {}), [result.datasets]);
  const kinds = useMemo(() => new Map(result.variables.map((variable) => [variable.id, variable.kind])), [result.variables]);

  const panels = useMemo(() => {
    if (picked.length === 0) return [];
    if (mode === "phase") {
      if (!across) return [];
      const spec = { id: null, title: "Phase plot", kind: mode, x: across, y: [...picked] };
      return planPanels(spec, result.datasets, visible, labels).map((panel) => ({
        ...panel,
        title: `${panel.unit} against ${panel.xLabel}`,
      }));
    }
    return groupByUnit(picked, labels).flatMap(({ names }) => {
      const title = names.length === 1 ? labels(names[0]!).label : `${names.length} variables`;
      return planPanels({ id: null, title, kind: mode, x: "time", y: names }, result.datasets, visible, labels);
    });
  }, [picked, mode, across, result.datasets, visible, labels]);

  return (
    <section aria-labelledby="explore" className="flex flex-col gap-4 rounded-lg border border-line bg-panel p-4">
      <h2 id="explore">Explore variables</h2>
      <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_14rem]">
        <MultiPicker
          label="Variables to draw"
          options={available.map((id) => {
            const kind = kinds.get(id);
            return { id, label: labels(id).label, detail: kind ? KIND_NAMES[kind].one : undefined };
          })}
          value={picked}
          onChange={setPicked}
        />
        <div className="flex flex-col gap-3">
          <Field label="Chart">
            <Select value={mode} onChange={(event) => setMode(event.target.value as Mode)}>
              <option value="line">Lines over time</option>
              <option value="area">Areas over time</option>
              <option value="stacked">Stacked areas</option>
              <option value="phase">Phase plot</option>
            </Select>
          </Field>
          {mode === "phase" && (
            <Field label="Horizontal axis">
              <Select value={across} onChange={(event) => setAcross(event.target.value)}>
                <option value="" disabled>
                  Choose a variable
                </option>
                {available.map((id) => (
                  <option key={id} value={id}>
                    {labels(id).label}
                  </option>
                ))}
              </Select>
            </Field>
          )}
        </div>
      </div>
      {panels.length > 0 && (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-4 2xl:grid-cols-2">
          {panels.map((panel) => (
            <PanelChart key={`${panel.id}:${mode}:${across}`} panel={panel} {...chart} />
          ))}
        </div>
      )}
    </section>
  );
}
