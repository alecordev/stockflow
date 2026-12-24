"use client";

import { useEffect, useMemo, useState } from "react";
import type { DiscoverySpec } from "@/lib/api";
import { readNamedSpecs } from "@/lib/definition";
import { outcomeText } from "@/lib/discovery";
import { humanize } from "@/lib/names";
import { buildDiscovery, type ConstraintRow } from "@/lib/specs";
import { Field, NumberInput } from "../ui/field";
import type { Choice, SetupProps } from "./run-panel";
import { SpecChoice } from "./spec-choice";
import { DistributionRows, firstRows, ReduceSelect, useSimulated, VariableSelect } from "./spec-parts";

function summarize({ outcome, parameters }: Partial<DiscoverySpec>): string {
  if (!outcome) return "";
  const wanted = outcomeText({ ...outcome, label: humanize(outcome.variable), reduce: outcome.reduce ?? "final", min: outcome.min ?? null, max: outcome.max ?? null });
  return `When is the ${wanted}? Varies ${Object.keys(parameters ?? {}).map(humanize).join(", ")}`;
}

/** Which conditions lead to an outcome, such as the failure of a policy. */
export function DiscoverySetup({ modelId, definition, constants, onChange }: SetupProps<DiscoverySpec>) {
  const named = useMemo(() => readNamedSpecs<DiscoverySpec>(definition, "discovery"), [definition]);
  const [name, setName] = useState<string | null>(named[0]?.name ?? null);
  const [outcome, setOutcome] = useState<ConstraintRow>({ variable: "", reduce: "final", min: undefined, max: undefined });
  const [rows, setRows] = useState(() => firstRows(constants, 3));
  const [runs, setRuns] = useState<number | undefined>(1000);
  const [seed, setSeed] = useState<number | undefined>(1);
  const variables = useSimulated(modelId);

  const result = useMemo<Choice<DiscoverySpec>>(() => {
    if (name !== null) return { value: name, problem: null };
    const { spec, problem } = buildDiscovery({ outcome, rows, runs, seed });
    return spec ? { value: spec, problem: null } : { value: null, problem };
  }, [name, outcome, rows, runs, seed]);
  useEffect(() => onChange(result), [result, onChange]);

  return (
    <div className="flex flex-col gap-4 p-4">
      <SpecChoice
        legend="Discovery"
        value={name}
        onChange={setName}
        names={named.map(({ name: id, spec }) => ({ name: id, summary: summarize(spec) }))}
      />
      <p className="text-sm text-muted">
        Runs many futures and looks for the simplest conditions under which an outcome happens. Changed constants below stay fixed: use them
        to test a policy.
      </p>
      {name === null && (
        <>
          <div role="group" aria-label="Outcome" className="grid grid-cols-2 gap-2 rounded-md bg-sunken p-3">
            <div className="col-span-2">
              <VariableSelect label="Outcome of interest" variables={variables} value={outcome.variable} onChange={(variable) => setOutcome({ ...outcome, variable })} />
            </div>
            <div className="col-span-2">
              <ReduceSelect value={outcome.reduce} onChange={(reduce) => setOutcome({ ...outcome, reduce })} />
            </div>
            <Field label="Is above">
              <NumberInput value={outcome.min} placeholder="No limit" onChange={(min) => setOutcome({ ...outcome, min })} />
            </Field>
            <Field label="Is below">
              <NumberInput value={outcome.max} placeholder="No limit" onChange={(max) => setOutcome({ ...outcome, max })} />
            </Field>
          </div>
          <DistributionRows constants={constants} rows={rows} onChange={setRows} label="Uncertain" add="Add an uncertain constant" />
          <div className="grid grid-cols-2 gap-3">
            <Field label="Runs">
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
