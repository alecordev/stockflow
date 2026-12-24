"use client";

import { X } from "lucide-react";
import { useId, useState } from "react";
import { TextInput } from "./field";

/** Search box over a list of checkboxes, with the chosen entries shown above as removable tags. */
export function MultiPicker({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: readonly { id: string; label: string; detail?: string }[];
  value: readonly string[];
  onChange: (value: readonly string[]) => void;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const wanted = text.trim().toLowerCase();
  const found = options.filter((option) => `${option.label} ${option.id}`.toLowerCase().includes(wanted));
  const names = new Map(options.map((option) => [option.id, option.label]));
  const toggle = (item: string) =>
    onChange(value.includes(item) ? value.filter((other) => other !== item) : [...value, item]);
  return (
    <div role="group" aria-labelledby={id} className="flex flex-col gap-2 text-sm">
      <span id={id} className="text-muted">
        {label}
      </span>
      {value.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {value.map((item) => (
            <li key={item}>
              <button
                type="button"
                onClick={() => toggle(item)}
                aria-label={`Remove ${names.get(item) ?? item}`}
                className="flex min-h-7 items-center gap-1 rounded-full bg-ink px-2.5 text-left font-semibold text-panel"
              >
                {names.get(item) ?? item} <X aria-hidden className="size-3.5" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <TextInput
        type="search"
        placeholder="Find a variable"
        aria-label={`Find in ${label.toLowerCase()}`}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      <ul className="max-h-44 overflow-y-auto rounded-md border border-line">
        {found.map((option) => (
          <li key={option.id}>
            <label className="flex items-center gap-2 px-2.5 py-1.5 hover:bg-ink/8">
              <input
                type="checkbox"
                className="size-4 shrink-0 accent-ink"
                checked={value.includes(option.id)}
                onChange={() => toggle(option.id)}
              />
              <span className="min-w-0 flex-1 wrap-anywhere">{option.label}</span>
              {option.detail && <span className="text-xs text-muted">{option.detail}</span>}
            </label>
          </li>
        ))}
        {found.length === 0 && <li className="px-2.5 py-2 text-muted">No variable has this name.</li>}
      </ul>
    </div>
  );
}
