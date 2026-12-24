"use client";

import { useId } from "react";

/** Radio list of the definitions in a model, with "define here" as the last choice. */
export function SpecChoice({
  legend,
  names,
  value,
  onChange,
}: {
  legend: string;
  names: readonly { name: string; summary: string }[];
  /** `null` stands for the form. */
  value: string | null;
  onChange: (value: string | null) => void;
}) {
  const group = useId();
  if (names.length === 0) return <h2 className="text-[0.9375rem]">{legend}</h2>;
  const options = [...names.map((item) => ({ ...item, key: item.name as string | null })), { key: null, name: "Define here", summary: "" }];
  return (
    <fieldset>
      <legend className="mb-1 font-semibold">{legend}</legend>
      {options.map(({ key, name, summary }) => (
        <label key={key ?? "\u0000form"} className="flex items-start gap-2.5 py-1 text-sm">
          <input
            type="radio"
            name={group}
            className="mt-1 size-4 shrink-0 accent-ink"
            checked={value === key}
            onChange={() => onChange(key)}
          />
          <span className="min-w-0">
            <span className="block font-semibold">{key === null ? name : name.replaceAll("_", " ")}</span>
            {summary && <span className="block text-muted">{summary}</span>}
          </span>
        </label>
      ))}
    </fieldset>
  );
}
