"use client";

import { useEffect, useMemo, useState } from "react";
import type { OptimizationSpec, Reduction } from "@/lib/api";
import { readDataNames, readNamedSpecs } from "@/lib/definition";
import { humanize } from "@/lib/names";
import { buildOptimization } from "@/lib/specs";
import { Field, NumberInput, Select } from "../ui/field";
import type { Choice, SetupProps } from "./run-panel";
import { SpecChoice } from "./spec-choice";
import { firstRanges, RangeRows, ReduceSelect, useSimulated, VariableSelect } from "./spec-parts";

type Goal = OptimizationSpec["goal"];

function summarize(spec: Partial<OptimizationSpec>): string {
  const variable = humanize(spec.variable ?? "");
  const by = Object.keys(spec.parameters ?? {}).map(humanize).join(", ");
  const aim =
    spec.goal === "fit"
      ? `Fit ${variable} to ${humanize(spec.data ?? "data")}`
      : `${spec.goal === "minimize" ? "Minimize" : "Maximize"} ${spec.reduce ?? "final"} ${variable}`;
  return `${aim} by adjusting ${by}`;
}

export function OptimizationSetup({ modelId, definition, constants, onChange }: SetupProps<OptimizationSpec>) {
  const named = useMemo(() => readNamedSpecs<OptimizationSpec>(definition, "optimization"), [definition]);
  const dataNames = useMemo(() => readDataNames(definition), [definition]);
  const [name, setName] = useState<string | null>(named[0]?.name ?? null);
  const [goal, setGoal] = useState<Goal>("maximize");
  const [variable, setVariable] = useState("");
  const [reduce, setReduce] = useState<Reduction>("final");
  const [data, setData] = useState(dataNames[0] ?? "");
  const [rows, setRows] = useState(() => firstRanges(constants, 1));
  const [maxEvaluations, setMaxEvaluations] = useState<number | undefined>(300);
  const variables = useSimulated(modelId);

  const result = useMemo<Choice<OptimizationSpec>>(() => {
    if (name !== null) return { value: name, problem: null };
    const { spec, problem } = buildOptimization({ goal, variable, reduce, data, rows, maxEvaluations });
    return spec ? { value: spec, problem: null } : { value: null, problem };
  }, [name, goal, variable, reduce, data, rows, maxEvaluations]);
  useEffect(() => onChange(result), [result, onChange]);

  return (
    <div className="flex flex-col gap-4 p-4">
      <SpecChoice
        legend="Goal"
        value={name}
        onChange={setName}
        names={named.map(({ name: id, spec }) => ({ name: id, summary: summarize(spec) }))}
      />
      {name === null && (
        <>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Aim">
              <Select value={goal} onChange={(event) => setGoal(event.target.value as Goal)}>
                <option value="maximize">Maximize</option>
                <option value="minimize">Minimize</option>
                <option value="fit" disabled={dataNames.length === 0}>
                  Fit to data
                </option>
              </Select>
            </Field>
            {goal === "fit" ? (
              <Field label="Data series">
                <Select value={data} onChange={(event) => setData(event.target.value)}>
                  {dataNames.map((item) => (
                    <option key={item} value={item}>
                      {humanize(item)}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : (
              <ReduceSelect value={reduce} onChange={setReduce} />
            )}
            <div className="col-span-2">
              <VariableSelect variables={variables} value={variable} onChange={setVariable} />
            </div>
          </div>
          <RangeRows constants={constants} rows={rows} onChange={setRows} />
          <Field label="Evaluations at most">
            <NumberInput value={maxEvaluations} onChange={setMaxEvaluations} />
          </Field>
        </>
      )}
    </div>
  );
}
