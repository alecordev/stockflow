"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";
import { api, type Block, type Run, type SimulateResult } from "@/lib/api";
import { createLabelLookup } from "@/lib/names";
import { readConstants } from "@/lib/definition";
import { keys, useResults, useRunSource } from "@/lib/queries";
import { fitBlock, slidable, type RunBlock } from "@/lib/stories";
import { LoadError, Loading } from "../ui/feedback";
import { Field, Select, TextInput } from "../ui/field";
import { MultiPicker } from "../ui/multi-picker";
import { RunPicker } from "./run-picker";

/** Fields of one block. `onRun` hands over the record of a chosen run, which the preview needs. */
export function BlockForm({
  block,
  run,
  onChange,
  onRun,
}: {
  block: Block;
  run: Run | undefined;
  onChange: (update: (block: Block) => Block) => void;
  onRun: (run: Run) => void;
}) {
  if (block.kind === "text") return <TextForm text={block.markdown} onChange={(markdown) => onChange(() => ({ kind: "text", markdown }))} />;
  return <RunForm block={block} run={run} onChange={onChange} onRun={onRun} />;
}

function TextForm({ text, onChange }: { text: string; onChange: (text: string) => void }) {
  return (
    <div className="flex flex-col gap-1.5">
      <textarea
        aria-label="Text"
        value={text}
        rows={Math.min(24, Math.max(5, text.split("\n").length + 2 + Math.floor(text.length / 110)))}
        onChange={(event) => onChange(event.target.value)}
        className="w-full rounded-md border border-line-strong bg-panel px-3 py-2 leading-relaxed"
      />
      <p className="text-sm text-muted">
        <code>**bold**</code>, <code>*italic*</code>, <code># Heading</code>, <code>- item</code>, <code>[text](https://address)</code>
      </p>
    </div>
  );
}

function RunForm({ block, run, onChange, onRun }: { block: RunBlock; run: Run | undefined; onChange: (update: (block: Block) => Block) => void; onRun: (run: Run) => void }) {
  const client = useQueryClient();
  const results = useResults(block.run_id, block.run_id !== "" && block.kind !== "diagram");
  const pick = (next: Run) => {
    onRun(next);
    onChange((current) => (current.kind === "text" ? current : { ...current, run_id: next.id }));
    if (block.kind === "diagram") return;
    void Promise.all([
      client.fetchQuery({ queryKey: keys.results(next.id), queryFn: ({ signal }) => api.getResults(next.id, signal), staleTime: Infinity }),
      block.kind === "sliders" ? api.getModel(next.model_id).catch(() => null) : null,
    ]).then(
      // Another run may have been chosen while this one was loading.
      ([result, model]) => onChange((current) => (current.kind !== "text" && current.run_id === next.id ? fitBlock(current, result, model?.definition) : current)),
      () => undefined, // The form shows the same failure below.
    );
  };
  const result = results.data?.kind === "simulate" ? results.data : null;
  return (
    <div className="flex flex-col gap-4">
      <RunPicker run={run} onPick={pick} />
      {results.isError && <LoadError what="the results of this run" error={results.error} onRetry={() => void results.refetch()} />}
      {block.run_id !== "" && block.kind !== "diagram" && results.isPending && <Loading what="results" />}
      {result && <Choices block={block} result={result} onChange={(next) => onChange(() => next)} />}
      {block.run_id !== "" && (
        <Field label="Caption" hint="One sentence that says what to see here.">
          <TextInput
            value={block.caption}
            onChange={(event) => onChange((current) => (current.kind === "text" ? current : { ...current, caption: event.target.value }))}
          />
        </Field>
      )}
    </div>
  );
}

function Choices({ block, result, onChange }: { block: RunBlock; result: SimulateResult; onChange: (block: Block) => void }) {
  const source = useRunSource(block.run_id, block.kind === "sliders");
  const { variables, constants } = useMemo(() => {
    const labels = createLabelLookup(result.variables);
    const series = Object.keys(result.datasets[0]?.series ?? {}).map((id) => ({ id, label: labels(id).label, detail: labels(id).unit }));
    // An array is offered as a whole too, since a model's charts name it that way.
    const whole = result.variables
      .filter(({ id }) => series.some((item) => item.id.startsWith(`${id}[`)))
      .map(({ id, label, unit }) => ({ id, label: `${label}, all`, detail: unit }));
    const known = new Map(readConstants(source.data?.definition ?? {}).map((constant) => [constant.id, constant]));
    const constants = slidable(result).map((id) => ({ id, label: known.get(id)?.label ?? labels(id).label, detail: known.get(id)?.unit ?? "" }));
    return { variables: [...whole, ...series], constants };
  }, [result, source.data]);
  const names = result.datasets.map((item) => item.name);
  const scenario = (value: string, change: (name: string) => void) =>
    names.length > 1 && (
      <Field label="Scenario">
        <Select value={value} onChange={(event) => change(event.target.value)}>
          {result.datasets.map((item) => (
            <option key={item.name} value={item.name}>
              {item.title}
            </option>
          ))}
        </Select>
      </Field>
    );
  switch (block.kind) {
    case "diagram":
      return null;
    case "chart":
      return (
        <div className="grid gap-4 md:grid-cols-2">
          <div className="flex flex-col gap-4">
            <Field label="Chart">
              <Select value={block.chart ?? ""} onChange={(event) => onChange({ ...block, chart: event.target.value || null })}>
                {result.charts.map((chart) => (
                  <option key={chart.id} value={chart.id}>
                    {chart.title}
                  </option>
                ))}
                <option value="">Variables of your choice</option>
              </Select>
            </Field>
            {names.length > 1 && (
              <fieldset className="flex flex-col gap-1.5 text-sm">
                <legend className="mb-1 text-muted">Scenarios</legend>
                {result.datasets.map((item) => {
                  const on = block.datasets.length === 0 || block.datasets.includes(item.name);
                  return (
                    <label key={item.name} className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        className="size-4 accent-ink"
                        checked={on}
                        onChange={() => {
                          const next = names.filter((name) => (name === item.name ? !on : block.datasets.length === 0 || block.datasets.includes(name)));
                          // An empty list means all scenarios, also those of a run chosen later.
                          if (next.length > 0) onChange({ ...block, datasets: next.length === names.length ? [] : next });
                        }}
                      />
                      {item.title}
                    </label>
                  );
                })}
              </fieldset>
            )}
          </div>
          {block.chart === null && (
            <MultiPicker label="Variables" options={variables} value={block.variables} onChange={(next) => onChange({ ...block, variables: [...next] })} />
          )}
        </div>
      );
    case "numbers":
      return (
        <div className="grid gap-4 md:grid-cols-2">
          <MultiPicker label="Variables, at the end of the run" options={variables} value={block.variables} onChange={(next) => onChange({ ...block, variables: [...next] })} />
          {scenario(block.dataset, (dataset) => onChange({ ...block, dataset }))}
        </div>
      );
    case "sliders":
      return (
        <div className="grid gap-4 md:grid-cols-2">
          <MultiPicker label="Constants to move" options={constants} value={block.constants} onChange={(next) => onChange({ ...block, constants: [...next] })} />
          <MultiPicker label="Variables to draw" options={variables} value={block.variables} onChange={(next) => onChange({ ...block, variables: [...next] })} />
        </div>
      );
    case "map":
      if (result.maps.length === 0) return <p className="text-sm text-muted">The model of this run had no map. Add one in the model, run it again, and choose that run.</p>;
      return (
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Map">
            <Select value={block.map} onChange={(event) => onChange({ ...block, map: event.target.value })}>
              {result.maps.map((map) => (
                <option key={map.id} value={map.id}>
                  {map.title}
                </option>
              ))}
            </Select>
          </Field>
          {scenario(block.dataset, (dataset) => onChange({ ...block, dataset }))}
        </div>
      );
  }
}
