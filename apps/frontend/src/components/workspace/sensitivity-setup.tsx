"use client";

import { useEffect, useMemo, useState } from "react";
import type { SensitivitySpec } from "@/lib/api";
import { readNamedSpecs } from "@/lib/definition";
import { plural } from "@/lib/format";
import { humanize } from "@/lib/names";
import { buildSensitivity } from "@/lib/specs";
import { Field, NumberInput, Select } from "../ui/field";
import { MultiPicker } from "../ui/multi-picker";
import type { Choice, SetupProps } from "./run-panel";
import { SpecChoice } from "./spec-choice";
import { DistributionRows, firstRows, useSimulated } from "./spec-parts";

type Method = NonNullable<SensitivitySpec["method"]>;

function summarize(spec: Partial<SensitivitySpec>): string {
  const names = Object.keys(spec.parameters ?? {}).map(humanize).join(", ");
  if (spec.method === "sobol") return `Shares of the variance due to ${names}`;
  return `${spec.runs ? `${plural(spec.runs, "run")}, varies ` : "Varies "}${names}`;
}

export function SensitivitySetup({ modelId, definition, constants, onChange }: SetupProps<SensitivitySpec>) {
  const named = useMemo(() => readNamedSpecs<SensitivitySpec>(definition, "sensitivity"), [definition]);
  const [name, setName] = useState<string | null>(named[0]?.name ?? null);
  const [rows, setRows] = useState(() => firstRows(constants, 1));
  const [outputs, setOutputs] = useState<readonly string[]>([]);
  const [method, setMethod] = useState<Method>("monte_carlo");
  const [runs, setRuns] = useState<number | undefined>(200);
  const [sampling, setSampling] = useState<SensitivitySpec["sampling"]>("latin_hypercube");
  const [seed, setSeed] = useState<number | undefined>(1);
  const observable = useSimulated(modelId);

  const result = useMemo<Choice<SensitivitySpec>>(() => {
    if (name !== null) return { value: name, problem: null };
    const { spec, problem } = buildSensitivity({ method, rows, outputs, runs, sampling, seed });
    return spec ? { value: spec, problem: null } : { value: null, problem };
  }, [name, method, rows, outputs, runs, sampling, seed]);
  useEffect(() => onChange(result), [result, onChange]);

  return (
    <div className="flex flex-col gap-4 p-4">
      <SpecChoice
        legend="Analysis"
        value={name}
        onChange={setName}
        names={named.map(({ name: id, spec }) => ({ name: id, summary: summarize(spec) }))}
      />
      {name === null && (
        <>
          <Field
            label="Question"
            hint={
              method === "sobol"
                ? `Needs about ${((runs ?? 0) * (rows.length + 2)).toLocaleString("en-US")} simulations.`
                : undefined
            }
          >
            <Select value={method} onChange={(event) => setMethod(event.target.value as Method)}>
              <option value="monte_carlo">How far can results spread?</option>
              <option value="sobol">Which constant causes the spread? (Sobol)</option>
            </Select>
          </Field>
          <DistributionRows constants={constants} rows={rows} onChange={setRows} add="Vary another constant" />
          <MultiPicker label="Variables to observe" options={observable} value={outputs} onChange={setOutputs} />
          <div className="grid grid-cols-2 gap-3">
            <Field label={method === "sobol" ? "Base sample" : "Runs"}>
              <NumberInput value={runs} onChange={setRuns} />
            </Field>
            <Field label="Seed">
              <NumberInput value={seed} placeholder="From model" onChange={setSeed} />
            </Field>
            {method === "monte_carlo" && (
              <div className="col-span-2">
                <Field label="Sampling">
                  <Select value={sampling} onChange={(event) => setSampling(event.target.value as SensitivitySpec["sampling"])}>
                    <option value="latin_hypercube">Latin hypercube</option>
                    <option value="random">Random</option>
                  </Select>
                </Field>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
