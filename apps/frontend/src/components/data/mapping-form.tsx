"use client";

import type { DataPreview, Definition } from "@/lib/api";
import { CALENDAR_UNITS } from "@/lib/dates";
import { readDataNames } from "@/lib/definition";
import { calendarNeeds, seriesRows, splitColumns, type ImportForm, type SeriesRow } from "@/lib/measurements";
import { Notice } from "../ui/feedback";
import { Field, NumberInput, Select, TextInput } from "../ui/field";

const MODES: { value: SeriesRow["mode"]; label: string }[] = [
  { value: "linear", label: "On a straight line" },
  { value: "hold", label: "Stays until the next one" },
  { value: "extrapolate", label: "Straight line, also beyond the ends" },
];

/** Which column is the time, and what each of the others is called, measured in and scaled by. */
export function MappingForm({
  preview,
  definition,
  form,
  onChange,
}: {
  preview: DataPreview;
  definition: Definition;
  form: ImportForm;
  onChange: (form: ImportForm) => void;
}) {
  const existing = new Set(readDataNames(definition));
  const splits = splitColumns(preview).filter((column) => column.name !== form.time);
  const needs = calendarNeeds(preview, form.time, definition);
  const numeric = preview.columns.filter((column) => column.name !== form.time && column.name !== form.split && column.kind === "number");
  const chosen = [...new Set(form.rows.map((row) => row.column))];
  const rebuild = (columns: readonly string[], split: string, time = form.time) =>
    onChange({ ...form, time, split, rows: seriesRows(preview, columns.filter((column) => column !== time && column !== split), split, definition) });
  const patch = (index: number, change: Partial<SeriesRow>) =>
    onChange({ ...form, rows: form.rows.map((row, at) => (at === index ? { ...row, ...change } : row)) });

  return (
    <div className="flex flex-col gap-5">
      <div className="grid items-start gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Field label="Time is in">
          <Select value={form.time} onChange={(event) => rebuild(chosen, form.split === event.target.value ? "" : form.split, event.target.value)}>
            <option value="" disabled>
              Choose a column
            </option>
            {preview.columns.map((column) => (
              <option key={column.name} value={column.name}>
                {column.name}
              </option>
            ))}
          </Select>
        </Field>
        {splits.length > 0 && (
          <Field label="Separate series by" hint="For tables that list several places or groups below each other.">
            <Select value={form.split} onChange={(event) => rebuild(chosen, event.target.value)}>
              <option value="">Nothing: each column is one series</option>
              {splits.map((column) => (
                <option key={column.name} value={column.name}>
                  {column.name} ({column.values!.length} different)
                </option>
              ))}
            </Select>
          </Field>
        )}
        {needs.origin && (
          <Field label="Date at time 0 of the model" hint="The model has no calendar yet. Empty: the first date of the data.">
            <TextInput type="date" value={form.origin} onChange={(event) => onChange({ ...form, origin: event.target.value })} />
          </Field>
        )}
        {needs.unit && (
          <Field label="Unit of time in the model" hint="The model names none yet.">
            <Select value={form.unit} onChange={(event) => onChange({ ...form, unit: event.target.value })}>
              <option value="">As the data are spaced</option>
              {CALENDAR_UNITS.map((unit) => (
                <option key={unit} value={unit}>
                  {unit}
                </option>
              ))}
            </Select>
          </Field>
        )}
      </div>

      {numeric.length > 0 && (
        <fieldset>
          <legend className="mb-1 text-sm text-muted">Columns with measurements</legend>
          <div className="flex flex-wrap gap-x-5 gap-y-1">
            {numeric.map((column) => (
              <label key={column.name} className="flex items-center gap-2 py-1 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-ink"
                  checked={chosen.includes(column.name)}
                  onChange={(event) =>
                    rebuild(
                      numeric.map((item) => item.name).filter((name) => (name === column.name ? event.target.checked : chosen.includes(name))),
                      form.split,
                    )
                  }
                />
                {column.name}
              </label>
            ))}
          </div>
        </fieldset>
      )}
      {numeric.length === 0 && <Notice tone="warn">No other column holds numbers, so there is nothing to import.</Notice>}

      <ul className="flex flex-col gap-3">
        {form.rows.map((row, index) => (
          <li key={`${row.column}:${row.part}`} className={`rounded-lg border border-line bg-panel p-4 ${row.included ? "" : "opacity-60"}`}>
            <div className="mb-3 flex flex-wrap items-center gap-x-3 text-sm">
              {row.part === null ? (
                <span className="font-semibold">{row.column}</span>
              ) : (
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    className="size-4 accent-ink"
                    checked={row.included}
                    onChange={(event) => patch(index, { included: event.target.checked })}
                  />
                  <span className="font-semibold">
                    {row.column}, {row.part}
                  </span>
                </label>
              )}
              {existing.has(row.name) && row.included && <span className="text-warn">Replaces the series “{row.name}” of the model</span>}
            </div>
            {row.included && (
              <div className="grid grid-cols-2 items-start gap-3 md:grid-cols-[1.2fr_1.4fr_1fr_5.5rem_1.4fr]">
                <Field label="Name in equations">
                  <TextInput className="font-mono" spellCheck={false} value={row.name} onChange={(event) => patch(index, { name: event.target.value })} />
                </Field>
                <Field label="Label">
                  <TextInput value={row.label} onChange={(event) => patch(index, { label: event.target.value })} />
                </Field>
                <Field label="Unit">
                  <TextInput value={row.unit} onChange={(event) => patch(index, { unit: event.target.value })} />
                </Field>
                <Field label="Multiply by">
                  <NumberInput value={row.factor} onChange={(factor) => patch(index, { factor })} />
                </Field>
                <div className="max-md:col-span-2">
                  <Field label="Between measurements">
                    <Select value={row.mode} onChange={(event) => patch(index, { mode: event.target.value as SeriesRow["mode"] })}>
                      {MODES.map((mode) => (
                        <option key={mode.value} value={mode.value}>
                          {mode.label}
                        </option>
                      ))}
                    </Select>
                  </Field>
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>

      <div className="grid gap-4 sm:grid-cols-2 lg:max-w-2xl">
        <Field label="Empty cells">
          <Select value={form.missing} onChange={(event) => onChange({ ...form, missing: event.target.value as ImportForm["missing"] })}>
            <option value="skip">Leave them out</option>
            <option value="zero">Count them as zero</option>
            <option value="error">Stop and tell me</option>
          </Select>
        </Field>
        <Field label="Several rows with the same time">
          <Select value={form.duplicates} onChange={(event) => onChange({ ...form, duplicates: event.target.value as ImportForm["duplicates"] })}>
            <option value="error">Stop and tell me</option>
            <option value="mean">Use their average</option>
            <option value="sum">Add them up</option>
            <option value="first">Use the first</option>
            <option value="last">Use the last</option>
          </Select>
        </Field>
      </div>
    </div>
  );
}
