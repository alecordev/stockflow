"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import type { CalibrationSpec } from "@/lib/api";
import { readDataNames, readNamedSpecs } from "@/lib/definition";
import { humanize } from "@/lib/names";
import { buildCalibration, type ObservationRow } from "@/lib/specs";
import { Notice } from "../ui/feedback";
import { Field, NumberInput, Select } from "../ui/field";
import type { Choice, SetupProps } from "./run-panel";
import { SpecChoice } from "./spec-choice";
import { AddButton, DistributionRows, firstRows, RowFrame, useSimulated, VariableSelect } from "./spec-parts";

function summarize(spec: Partial<CalibrationSpec>): string {
  const data = (spec.observations ?? []).map((item) => humanize(item.data)).join(", ");
  return `Estimates ${Object.keys(spec.parameters ?? {}).map(humanize).join(", ")} from ${data}`;
}

/** Bayesian calibration: which values of the constants agree with measurements. */
export function CalibrationSetup({
  modelId,
  definition,
  constants,
  measured = [],
  onChange,
}: SetupProps<CalibrationSpec> & {
  /** Data series that were just imported: the form starts with them. */
  measured?: readonly string[];
}) {
  const named = useMemo(() => readNamedSpecs<CalibrationSpec>(definition, "calibration"), [definition]);
  const dataNames = useMemo(() => readDataNames(definition), [definition]);
  const [name, setName] = useState<string | null>(measured.length > 0 ? null : (named[0]?.name ?? null));
  const fresh: ObservationRow = { variable: "", data: dataNames[0] ?? "", error: "normal" };
  const [observations, setObservations] = useState<ObservationRow[]>(() => {
    const known = measured.filter((item) => dataNames.includes(item));
    return known.length > 0 ? known.map((data) => ({ ...fresh, data })) : [fresh];
  });
  const [rows, setRows] = useState(() => firstRows(constants, 1));
  const [samples, setSamples] = useState<number | undefined>(4000);
  const [seed, setSeed] = useState<number | undefined>(1);
  const variables = useSimulated(modelId);

  const result = useMemo<Choice<CalibrationSpec>>(() => {
    if (name !== null) return { value: name, problem: null };
    if (dataNames.length === 0) return { value: null, problem: "Add a data series with measurements to the model first." };
    const { spec, problem } = buildCalibration({ observations, rows, samples, seed });
    return spec ? { value: spec, problem: null } : { value: null, problem };
  }, [name, dataNames, observations, rows, samples, seed]);
  useEffect(() => onChange(result), [result, onChange]);

  const patch = (index: number, change: Partial<ObservationRow>) =>
    setObservations(observations.map((row, at) => (at === index ? { ...row, ...change } : row)));

  return (
    <div className="flex flex-col gap-4 p-4">
      <SpecChoice
        legend="Calibration"
        value={name}
        onChange={setName}
        names={named.map(({ name: id, spec }) => ({ name: id, summary: summarize(spec) }))}
      />
      {name === null && dataNames.length === 0 && (
        <Notice tone="info">
          A calibration compares a variable with measurements.{" "}
          <Link href={`/models/${encodeURIComponent(modelId)}/data`} className="font-semibold underline underline-offset-4">
            Add measurements from a file
          </Link>
          , or write them under <code className="font-mono">data</code> in the source of the model.
        </Notice>
      )}
      {name === null && dataNames.length > 0 && (
        <>
          <div className="flex flex-col gap-3">
            {observations.map((row, index) => (
              <RowFrame
                key={index}
                name={`Measurements ${index + 1}`}
                onRemove={observations.length > 1 ? () => setObservations(observations.filter((_, at) => at !== index)) : undefined}
              >
                <div className="col-span-6 pr-7">
                  <VariableSelect variables={variables} value={row.variable} onChange={(variable) => patch(index, { variable })} />
                </div>
                <div className="col-span-3">
                  <Field label="Measured by">
                    <Select value={row.data} onChange={(event) => patch(index, { data: event.target.value })}>
                      {dataNames.map((item) => (
                        <option key={item} value={item}>
                          {humanize(item)}
                        </option>
                      ))}
                    </Select>
                  </Field>
                </div>
                <div className="col-span-3">
                  <Field label="Error">
                    <Select value={row.error} onChange={(event) => patch(index, { error: event.target.value as ObservationRow["error"] })}>
                      <option value="normal">Constant</option>
                      <option value="lognormal">Grows with the value</option>
                    </Select>
                  </Field>
                </div>
              </RowFrame>
            ))}
            <AddButton onClick={() => setObservations([...observations, fresh])}>Add measurements</AddButton>
          </div>
          <p className="text-sm text-muted">What is known about each constant before looking at the data:</p>
          <DistributionRows constants={constants} rows={rows} onChange={setRows} label="Estimate" add="Estimate another constant" />
          <div className="grid grid-cols-2 gap-3">
            <Field label="Samples">
              <NumberInput value={samples} onChange={setSamples} />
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
