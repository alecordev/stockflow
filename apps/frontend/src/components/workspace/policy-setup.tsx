"use client";

import { useEffect, useMemo, useState } from "react";
import type { PolicySpec } from "@/lib/api";
import { readNamedSpecs } from "@/lib/definition";
import { humanize } from "@/lib/names";
import { buildPolicy, type ConstraintRow, type ObjectiveRow, type ParameterRow } from "@/lib/specs";
import { Field, NumberInput, Select } from "../ui/field";
import type { Choice, SetupProps } from "./run-panel";
import { SpecChoice } from "./spec-choice";
import { AddButton, DistributionRows, firstRanges, RangeRows, ReduceSelect, RowFrame, useSimulated, VariableSelect } from "./spec-parts";

type Measure = NonNullable<PolicySpec["measure"]>;

function summarize(spec: Partial<PolicySpec>): string {
  const goals = (spec.objectives ?? []).map((item) => `${item.goal} ${item.label || humanize(item.variable)}`).join(", ");
  return `${goals.charAt(0).toUpperCase()}${goals.slice(1)} by adjusting ${Object.keys(spec.parameters ?? {}).map(humanize).join(", ")}`;
}

/** Search for policies that trade several goals off. */
export function PolicySetup({ modelId, definition, constants, onChange }: SetupProps<PolicySpec>) {
  const named = useMemo(() => readNamedSpecs<PolicySpec>(definition, "policies"), [definition]);
  const [name, setName] = useState<string | null>(named[0]?.name ?? null);
  const [objectives, setObjectives] = useState<ObjectiveRow[]>([
    { variable: "", goal: "maximize", reduce: "mean" },
    { variable: "", goal: "minimize", reduce: "mean" },
  ]);
  const [constraints, setConstraints] = useState<ConstraintRow[]>([]);
  const [rows, setRows] = useState(() => firstRanges(constants, 1));
  const [uncertain, setUncertain] = useState<ParameterRow[]>([]);
  const [measure, setMeasure] = useState<Measure>("mean");
  const [futures, setFutures] = useState<number | undefined>(50);
  const [population, setPopulation] = useState<number | undefined>(40);
  const [generations, setGenerations] = useState<number | undefined>(40);
  const variables = useSimulated(modelId);

  const result = useMemo<Choice<PolicySpec>>(() => {
    if (name !== null) return { value: name, problem: null };
    const input = { objectives, constraints, rows, uncertain, measure, futures, population, generations };
    const { spec, problem } = buildPolicy(input);
    return spec ? { value: spec, problem: null } : { value: null, problem };
  }, [name, objectives, constraints, rows, uncertain, measure, futures, population, generations]);
  useEffect(() => onChange(result), [result, onChange]);

  const patchGoal = (index: number, change: Partial<ObjectiveRow>) =>
    setObjectives(objectives.map((row, at) => (at === index ? { ...row, ...change } : row)));
  const patchLimit = (index: number, change: Partial<ConstraintRow>) =>
    setConstraints(constraints.map((row, at) => (at === index ? { ...row, ...change } : row)));

  return (
    <div className="flex flex-col gap-4 p-4">
      <SpecChoice
        legend="Policy search"
        value={name}
        onChange={setName}
        names={named.map(({ name: id, spec }) => ({ name: id, summary: summarize(spec) }))}
      />
      {name === null && (
        <>
          <div className="flex flex-col gap-3">
            {objectives.map((row, index) => (
              <RowFrame
                key={index}
                name={`Goal ${index + 1}`}
                onRemove={objectives.length > 1 ? () => setObjectives(objectives.filter((_, at) => at !== index)) : undefined}
              >
                <div className="col-span-6 pr-7">
                  <VariableSelect
                    label={`Goal ${index + 1}`}
                    variables={variables}
                    value={row.variable}
                    onChange={(variable) => patchGoal(index, { variable })}
                  />
                </div>
                <div className="col-span-3">
                  <Field label="Aim">
                    <Select value={row.goal} onChange={(event) => patchGoal(index, { goal: event.target.value as ObjectiveRow["goal"] })}>
                      <option value="maximize">Maximize</option>
                      <option value="minimize">Minimize</option>
                    </Select>
                  </Field>
                </div>
                <div className="col-span-3">
                  <ReduceSelect value={row.reduce} onChange={(reduce) => patchGoal(index, { reduce })} />
                </div>
              </RowFrame>
            ))}
            <AddButton
              disabled={objectives.length >= 4}
              onClick={() => setObjectives([...objectives, { variable: "", goal: "maximize", reduce: "mean" }])}
            >
              Add a goal
            </AddButton>
          </div>
          <RangeRows constants={constants} rows={rows} onChange={setRows} />
          <details open={constraints.length > 0}>
            <summary className="text-sm font-semibold">Limits that must be respected</summary>
            <div className="mt-3 flex flex-col gap-3">
              {constraints.map((row, index) => (
                <RowFrame key={index} name={`Limit ${index + 1}`} onRemove={() => setConstraints(constraints.filter((_, at) => at !== index))}>
                  <div className="col-span-6 pr-7">
                    <VariableSelect variables={variables} value={row.variable} onChange={(variable) => patchLimit(index, { variable })} />
                  </div>
                  <div className="col-span-6">
                    <ReduceSelect value={row.reduce} onChange={(reduce) => patchLimit(index, { reduce })} />
                  </div>
                  <div className="col-span-3">
                    <Field label="Not below">
                      <NumberInput value={row.min} placeholder="No limit" onChange={(min) => patchLimit(index, { min })} />
                    </Field>
                  </div>
                  <div className="col-span-3">
                    <Field label="Not above">
                      <NumberInput value={row.max} placeholder="No limit" onChange={(max) => patchLimit(index, { max })} />
                    </Field>
                  </div>
                </RowFrame>
              ))}
              <AddButton onClick={() => setConstraints([...constraints, { variable: "", reduce: "min", min: undefined, max: undefined }])}>
                Add a limit
              </AddButton>
            </div>
          </details>
          <details open={uncertain.length > 0}>
            <summary className="text-sm font-semibold">Uncertain futures</summary>
            <div className="mt-3 flex flex-col gap-3">
              <p className="text-sm text-muted">Judge each policy over many values of constants that nobody controls.</p>
              <DistributionRows constants={constants} rows={uncertain} onChange={setUncertain} add="Add an uncertain constant" />
              {uncertain.length > 0 && (
                <div className="grid grid-cols-2 gap-3">
                  <Field label="Judge by">
                    <Select value={measure} onChange={(event) => setMeasure(event.target.value as Measure)}>
                      <option value="mean">Average future</option>
                      <option value="worst">Worst future</option>
                      <option value="p10">What 90% of futures beat</option>
                    </Select>
                  </Field>
                  <Field label="Futures">
                    <NumberInput value={futures} onChange={setFutures} />
                  </Field>
                </div>
              )}
            </div>
          </details>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Policies per round">
              <NumberInput value={population} onChange={setPopulation} />
            </Field>
            <Field label="Rounds">
              <NumberInput value={generations} onChange={setGenerations} />
            </Field>
          </div>
        </>
      )}
    </div>
  );
}
