"use client";

import { Plus, X } from "lucide-react";
import { useMemo } from "react";
import type { Reduction } from "@/lib/api";
import type { Constant } from "@/lib/definition";
import { useGraph } from "@/lib/queries";
import { defaultRow, DISTRIBUTION_FIELDS, type DistributionName, type ParameterRow, type RangeRow } from "@/lib/specs";
import { Button } from "../ui/button";
import { Field, NumberInput, Select } from "../ui/field";

/** Parts that the definitions of sensitivity, optimization, calibration and policies share. */

export const REDUCTIONS: { value: Reduction; label: string }[] = [
  { value: "final", label: "Final value" },
  { value: "mean", label: "Average" },
  { value: "min", label: "Lowest value" },
  { value: "max", label: "Highest value" },
  { value: "integral", label: "Total over time" },
];

const DISTRIBUTIONS: { value: DistributionName; label: string }[] = [
  { value: "uniform", label: "Uniform" },
  { value: "normal", label: "Normal" },
  { value: "lognormal", label: "Lognormal" },
  { value: "triangular", label: "Triangular" },
];

const SIMULATED = new Set(["stock", "flow", "auxiliary", "agent", "process"]);

/** Variables that a run computes, as opposed to constants, tables and data. */
export function useSimulated(modelId: string): { id: string; label: string }[] {
  const graph = useGraph(modelId);
  return useMemo(() => (graph.data?.nodes ?? []).filter((node) => SIMULATED.has(node.kind)), [graph.data]);
}

/** A framed entry of a list with a button that removes it. */
export function RowFrame({ name, onRemove, children }: { name: string; onRemove?: () => void; children: React.ReactNode }) {
  return (
    <div role="group" aria-label={name} className="relative grid grid-cols-6 gap-2 rounded-md bg-sunken p-3">
      {children}
      {onRemove && (
        <Button variant="quiet" size="icon" className="!absolute top-1 right-1 !size-7" aria-label={`Remove ${name}`} title="Remove" onClick={onRemove}>
          <X aria-hidden className="size-4" />
        </Button>
      )}
    </div>
  );
}

export function AddButton({ children, disabled, onClick }: { children: React.ReactNode; disabled?: boolean; onClick: () => void }) {
  return (
    <Button size="sm" className="self-start" disabled={disabled} onClick={onClick}>
      <Plus aria-hidden className="size-4" /> {children}
    </Button>
  );
}

export function VariableSelect({
  label = "Variable",
  variables,
  value,
  onChange,
}: {
  label?: string;
  variables: readonly { id: string; label: string }[];
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <Field label={label}>
      <Select value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="" disabled>
          Choose a variable
        </option>
        {variables.map((variable) => (
          <option key={variable.id} value={variable.id}>
            {variable.label}
          </option>
        ))}
      </Select>
    </Field>
  );
}

export function ReduceSelect({ value, onChange }: { value: Reduction; onChange: (value: Reduction) => void }) {
  return (
    <Field label="Measured as">
      <Select value={value} onChange={(event) => onChange(event.target.value as Reduction)}>
        {REDUCTIONS.map((item) => (
          <option key={item.value} value={item.value}>
            {item.label}
          </option>
        ))}
      </Select>
    </Field>
  );
}

function ConstantSelect({
  label,
  own,
  unused,
  onChange,
}: {
  label: string;
  own: Constant;
  unused: readonly Constant[];
  onChange: (constant: Constant) => void;
}) {
  const options = [own, ...unused];
  return (
    <div className="col-span-6 pr-7">
      <Field label={label}>
        <Select value={own.id} onChange={(event) => onChange(options.find((item) => item.id === event.target.value)!)}>
          {options.map((constant) => (
            <option key={constant.id} value={constant.id}>
              {constant.label}
            </option>
          ))}
        </Select>
      </Field>
    </div>
  );
}

const notIn = (constants: readonly Constant[], rows: readonly { constant: string }[]) =>
  constants.filter((constant) => !rows.some((row) => row.constant === constant.id));

/** Constants with a probability distribution each: varied, estimated or uncertain. */
export function DistributionRows({
  constants,
  rows,
  onChange,
  label = "Constant",
  add,
}: {
  constants: readonly Constant[];
  rows: readonly ParameterRow[];
  onChange: (rows: ParameterRow[]) => void;
  label?: string;
  add: string;
}) {
  const unused = notIn(constants, rows);
  const patch = (index: number, row: ParameterRow) => onChange(rows.map((old, at) => (at === index ? row : old)));
  return (
    <div className="flex flex-col gap-3">
      {rows.map((row, index) => {
        const own = constants.find((constant) => constant.id === row.constant);
        if (!own) return null;
        const fields = DISTRIBUTION_FIELDS[row.distribution];
        return (
          <RowFrame key={row.constant} name={own.label} onRemove={() => onChange(rows.filter((_, at) => at !== index))}>
            <ConstantSelect
              label={label}
              own={own}
              unused={unused}
              onChange={(constant) => patch(index, defaultRow(constant, row.distribution))}
            />
            <div className="col-span-6">
              <Field label="Distribution">
                <Select
                  value={row.distribution}
                  onChange={(event) => patch(index, defaultRow(own, event.target.value as DistributionName))}
                >
                  {DISTRIBUTIONS.map((item) => (
                    <option key={item.value} value={item.value}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            {fields.map((field) => (
              <div key={field.key} className={fields.length === 3 ? "col-span-2" : "col-span-3"}>
                <Field label={field.label}>
                  <NumberInput
                    value={row.values[field.key]}
                    onChange={(value) => patch(index, { ...row, values: { ...row.values, [field.key]: value } })}
                  />
                </Field>
              </div>
            ))}
          </RowFrame>
        );
      })}
      <AddButton disabled={unused.length === 0} onClick={() => onChange([...rows, defaultRow(unused[0]!)])}>
        {add}
      </AddButton>
    </div>
  );
}

const rangeOf = ({ id, min, max }: Constant): RangeRow => ({ constant: id, min, max });

/** The first constants of a model as rows, so that a form starts with something that works. */
export const firstRanges = (constants: readonly Constant[], count: number) => constants.slice(0, count).map(rangeOf);
export const firstRows = (constants: readonly Constant[], count: number) =>
  constants.slice(0, count).map((constant) => defaultRow(constant));

/** Constants that a search may move between two limits. */
export function RangeRows({
  constants,
  rows,
  onChange,
}: {
  constants: readonly Constant[];
  rows: readonly RangeRow[];
  onChange: (rows: RangeRow[]) => void;
}) {
  const unused = notIn(constants, rows);
  const patch = (index: number, change: Partial<RangeRow>) =>
    onChange(rows.map((row, at) => (at === index ? { ...row, ...change } : row)));
  return (
    <div className="flex flex-col gap-3">
      {rows.map((row, index) => {
        const own = constants.find((constant) => constant.id === row.constant);
        if (!own) return null;
        return (
          <RowFrame key={row.constant} name={own.label} onRemove={() => onChange(rows.filter((_, at) => at !== index))}>
            <ConstantSelect label="Adjust" own={own} unused={unused} onChange={(constant) => patch(index, rangeOf(constant))} />
            <div className="col-span-3">
              <Field label="From">
                <NumberInput value={row.min} onChange={(min) => patch(index, { min })} />
              </Field>
            </div>
            <div className="col-span-3">
              <Field label="To">
                <NumberInput value={row.max} onChange={(max) => patch(index, { max })} />
              </Field>
            </div>
          </RowFrame>
        );
      })}
      <AddButton disabled={unused.length === 0} onClick={() => onChange([...rows, rangeOf(unused[0]!)])}>
        Adjust another constant
      </AddButton>
    </div>
  );
}
