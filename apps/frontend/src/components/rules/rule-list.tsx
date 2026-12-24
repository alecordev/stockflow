"use client";

import type { Definition } from "@/lib/api";
import { activeName, readRules, ruleInWords } from "@/lib/rules";

/** The rules of a model in words. Choosing one selects its state in the diagram. */
export function RuleList({
  definition,
  selected,
  onSelect,
}: {
  definition: Definition;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const rules = readRules(definition);
  if (rules.length === 0) return null;
  return (
    <ul className="flex w-full flex-col gap-2 text-sm">
      {rules.map((rule) => {
        const id = activeName(rule.id);
        const { when, until, set } = ruleInWords(rule, definition);
        return (
          <li key={rule.id}>
            <button
              type="button"
              aria-pressed={id === selected}
              onClick={() => onSelect(id)}
              className="flex w-full flex-col gap-1 rounded-md border border-line p-3 text-left hover:bg-ink/8 aria-pressed:border-line-strong aria-pressed:bg-sunken"
            >
              <span className="font-semibold">{rule.label}</span>
              <span className="wrap-anywhere">{when}.</span>
              <span className="wrap-anywhere">{until}.</span>
              {set.map((line, index) => (
                <span key={index} className="wrap-anywhere text-muted">
                  While active: {line}.
                </span>
              ))}
              {rule.doc && <span className="text-muted">{rule.doc}</span>}
            </button>
          </li>
        );
      })}
    </ul>
  );
}
