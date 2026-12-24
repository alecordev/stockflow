"use client";

import { useEffect, useState, type ComponentProps } from "react";

const CONTROL =
  "h-9 w-full min-w-0 rounded-md border border-line-strong bg-panel px-2.5 text-sm text-ink placeholder:text-muted disabled:opacity-60";

export function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-sm">
      <span className="text-muted">{label}</span>
      {children}
      {hint && <span className="text-xs text-muted">{hint}</span>}
    </label>
  );
}

export function TextInput({ className = "", ...props }: ComponentProps<"input">) {
  return <input className={`${CONTROL} ${className}`} {...props} />;
}

export function Select({ className = "", ...props }: ComponentProps<"select">) {
  return <select className={`${CONTROL} ${className}`} {...props} />;
}

/** Number field that lets a person type freely and reports only complete numbers. */
export function NumberInput({
  value,
  onChange,
  className = "",
  ...props
}: Omit<ComponentProps<"input">, "value" | "onChange" | "type"> & {
  value: number | undefined;
  onChange: (value: number | undefined) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? (value === undefined ? "" : String(value));
  const invalid = draft !== null && draft.trim() !== "" && !Number.isFinite(Number(draft));
  return (
    <input
      inputMode="decimal"
      className={`${CONTROL} tabular aria-invalid:border-bad ${className}`}
      aria-invalid={invalid || undefined}
      value={shown}
      onChange={(event) => {
        const text = event.target.value;
        setDraft(text);
        if (text.trim() === "") onChange(undefined);
        else if (Number.isFinite(Number(text))) onChange(Number(text));
      }}
      onBlur={() => setDraft(null)}
      {...props}
    />
  );
}

export function SearchInput({ onSearch, ...props }: ComponentProps<"input"> & { onSearch: (text: string) => void }) {
  const [text, setText] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => onSearch(text), 120);
    return () => clearTimeout(timer);
  }, [text, onSearch]);
  return <TextInput type="search" value={text} onChange={(event) => setText(event.target.value)} {...props} />;
}
