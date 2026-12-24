"use client";

import { useEffect, useMemo, useState } from "react";
import type { InformationSpec } from "@/lib/api";
import { readNamedSpecs, type Scenario } from "@/lib/definition";
import { humanize } from "@/lib/names";
import { buildInformation, type ObjectiveRow, type ParameterRow } from "@/lib/specs";
import { Notice } from "../ui/feedback";
import { Field, NumberInput, Select } from "../ui/field";
import type { Choice, SetupProps } from "./run-panel";
import { SpecChoice } from "./spec-choice";
import { DistributionRows, firstRows, ReduceSelect, useSimulated, VariableSelect } from "./spec-parts";

/** What it would be worth to know an uncertain constant before choosing between scenarios. */
export function InformationSetup({
  modelId,
  definition,
  constants,
  scenarios,
  onChange,
}: SetupProps<InformationSpec> & { scenarios: readonly Scenario[] }) {
  const named = useMemo(() => readNamedSpecs<InformationSpec>(definition, "information"), [definition]);
  const [name, setName] = useState<string | null>(named[0]?.name ?? null);
  const [options, setOptions] = useState<readonly string[]>(() => scenarios.slice(0, 10).map((scenario) => scenario.name));
  const [objective, setObjective] = useState<ObjectiveRow>({ variable: "", goal: "maximize", reduce: "mean" });
  const [rows, setRows] = useState<ParameterRow[]>(() => {
    // A constant that a scenario sets is a choice, not something unknown.
    const free = constants.filter((constant) => !scenarios.some((scenario) => constant.id in scenario.overrides));
    return firstRows(free, 2);
  });
  const [runs, setRuns] = useState<number | undefined>(2000);
  const [seed, setSeed] = useState<number | undefined>(1);
  const variables = useSimulated(modelId);
  const titleOf = (id: string) => scenarios.find((scenario) => scenario.name === id)?.title ?? humanize(id);

  const result = useMemo<Choice<InformationSpec>>(() => {
    if (name !== null) return { value: name, problem: null };
    if (scenarios.length < 2) return { value: null, problem: "Write a second scenario into the model first." };
    const { spec, problem } = buildInformation({ options, objective, rows, runs, seed, scenarios });
    return spec ? { value: spec, problem: null } : { value: null, problem };
  }, [name, scenarios, options, objective, rows, runs, seed]);
  useEffect(() => onChange(result), [result, onChange]);

  const summarize = (spec: Partial<InformationSpec>) =>
    `Choose between ${(spec.options ?? []).map(titleOf).join(", ")} without knowing ${Object.keys(spec.uncertain ?? {}).map(humanize).join(", ")}`;

  return (
    <div className="flex flex-col gap-4 p-4">
      <SpecChoice
        legend="Value of information"
        value={name}
        onChange={setName}
        names={named.map(({ name: id, spec }) => ({ name: id, summary: summarize(spec) }))}
      />
      <p className="text-sm text-muted">Tells which unknown is worth measuring before you choose between scenarios.</p>
      {name === null && scenarios.length < 2 && (
        <Notice tone="info">
          The options are scenarios, and this model has only one. Write others under <code className="font-mono">scenarios</code> in the
          source.
        </Notice>
      )}
      {name === null && scenarios.length >= 2 && (
        <>
          <fieldset>
            <legend className="mb-1 text-sm text-muted">Options to choose from</legend>
            {scenarios.map((scenario) => (
              <label key={scenario.name} className="flex items-center gap-2.5 py-1 text-sm">
                <input
                  type="checkbox"
                  className="size-4 shrink-0 accent-ink"
                  checked={options.includes(scenario.name)}
                  onChange={(event) =>
                    setOptions(
                      scenarios
                        .map((item) => item.name)
                        .filter((item) => (item === scenario.name ? event.target.checked : options.includes(item))),
                    )
                  }
                />
                {scenario.title}
              </label>
            ))}
          </fieldset>
          <div role="group" aria-label="Goal" className="grid grid-cols-2 gap-2 rounded-md bg-sunken p-3">
            <div className="col-span-2">
              <VariableSelect label="Judge the options by" variables={variables} value={objective.variable} onChange={(variable) => setObjective({ ...objective, variable })} />
            </div>
            <Field label="Aim">
              <Select value={objective.goal} onChange={(event) => setObjective({ ...objective, goal: event.target.value as ObjectiveRow["goal"] })}>
                <option value="maximize">Maximize</option>
                <option value="minimize">Minimize</option>
              </Select>
            </Field>
            <ReduceSelect value={objective.reduce} onChange={(reduce) => setObjective({ ...objective, reduce })} />
          </div>
          <DistributionRows constants={constants} rows={rows} onChange={setRows} label="Not known" add="Add an unknown constant" />
          <div className="grid grid-cols-2 gap-3">
            <Field label="Futures">
              <NumberInput value={runs} onChange={setRuns} />
            </Field>
            <Field label="Seed">
              <NumberInput value={seed} placeholder="From model" onChange={setSeed} />
            </Field>
          </div>
        </>
      )}
    </div>
  );
}
