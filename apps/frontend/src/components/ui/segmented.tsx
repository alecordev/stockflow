"use client";

import { useId } from "react";

export type SegmentOption<T extends string> = { value: T; label: React.ReactNode; title?: string };

/** A radio group drawn as one control; arrow keys work because it is made of real radios. */
export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  stretch = false,
  columns,
}: {
  label: string;
  options: readonly SegmentOption<T>[];
  value: T;
  onChange: (value: T) => void;
  stretch?: boolean;
  /** Wraps many options into rows of this length. */
  columns?: 2 | 3;
}) {
  const name = useId();
  return (
    <fieldset
      className={`min-w-0 rounded-md border border-line-strong bg-sunken p-0.5 ${columns ? (columns === 3 ? "grid grid-cols-3" : "grid grid-cols-2") : "flex"} ${stretch || columns ? "w-full" : "w-fit max-w-full overflow-x-auto [scrollbar-width:none]"}`}
    >
      <legend className="sr-only">{label}</legend>
      {options.map((option) => (
        <label
          key={option.value}
          title={option.title}
          className={`relative flex h-8 items-center justify-center gap-1.5 rounded-[4px] px-3 text-sm font-semibold has-focus-visible:outline-2 has-focus-visible:outline-dye ${stretch ? "flex-1" : ""} ${value === option.value ? "bg-ink text-panel" : "text-muted hover:text-ink"}`}
        >
          <input
            type="radio"
            name={name}
            value={option.value}
            checked={value === option.value}
            onChange={() => onChange(option.value)}
            className="absolute inset-0 opacity-0"
          />
          {option.label}
        </label>
      ))}
    </fieldset>
  );
}
