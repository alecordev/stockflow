"use client";

import { useMemo, useState } from "react";
import type { Equation, ModelDetail } from "@/lib/api";
import { readTime } from "@/lib/definition";
import { useEquations } from "@/lib/queries";
import { KIND_NAMES, KindGlyph } from "../diagram/glyphs";
import { LoadError, Loading } from "../ui/feedback";
import { SearchInput } from "../ui/field";
import { Formula } from "../ui/formula";
import { Segmented } from "../ui/segmented";
import { EquilibriaPanel } from "./equilibria-panel";
import { TippingPanel } from "./tipping-panel";

type Form = "typeset" | "text";
const ORDER: Equation["kind"][] = ["stock", "flow", "auxiliary", "constant", "lookup", "data", "agent", "process"];

/** All equations of a model, typeset or as text, and its points of balance. */
export function EquationsView({ model, overrides }: { model: ModelDetail; overrides: Record<string, number> }) {
  const equations = useEquations(model.id, true);
  const [form, setForm] = useState<Form>("typeset");
  const [text, setText] = useState("");
  const groups = useMemo(() => {
    const wanted = text.trim().toLowerCase();
    const found = (equations.data?.equations ?? []).filter((item) =>
      `${item.label} ${item.id} ${item.text} ${item.doc}`.toLowerCase().includes(wanted),
    );
    return ORDER.flatMap((kind) => {
      const items = found.filter((item) => item.kind === kind);
      return items.length > 0 ? [{ kind, items }] : [];
    });
  }, [equations.data, text]);

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="sticky top-0 z-10 flex flex-wrap items-center gap-3 border-b border-line bg-panel px-4 py-2.5 sm:px-6">
        <SearchInput onSearch={setText} aria-label="Find an equation" placeholder="Find an equation" className="max-w-64" />
        <Segmented
          label="Form of the equations"
          value={form}
          onChange={setForm}
          options={[
            { value: "typeset", label: "Typeset" },
            { value: "text", label: "Text" },
          ]}
        />
      </div>
      <div className="flex max-w-5xl flex-col gap-7 px-4 py-5 sm:px-6">
        {equations.isPending && <Loading what="equations" />}
        {equations.isError && <LoadError what="the equations" error={equations.error} onRetry={() => void equations.refetch()} />}
        {equations.isSuccess && groups.length === 0 && <p className="text-muted">No equation matches.</p>}
        {groups.map(({ kind, items }) => (
          <section key={kind} aria-label={KIND_NAMES[kind].many}>
            <h2 className="flex items-center gap-2">
              <KindGlyph kind={kind} className="size-5" /> {KIND_NAMES[kind].many}
            </h2>
            <ul className="mt-2 divide-y divide-line border-y border-line">
              {items.map((item) => (
                <li key={item.id} className="py-3">
                  <p className="flex flex-wrap items-baseline gap-x-3 text-sm">
                    <span className="font-semibold">{item.label}</span>
                    {item.unit && <span className="text-muted">{item.unit}</span>}
                  </p>
                  {form === "typeset" && item.latex ? (
                    <Formula latex={item.latex} display className="py-1 text-left" />
                  ) : (
                    <p className="py-1 font-mono text-[0.8125rem] whitespace-pre-wrap wrap-anywhere">{item.text}</p>
                  )}
                  {item.doc && <p className="max-w-[75ch] text-sm text-muted">{item.doc}</p>}
                </li>
              ))}
            </ul>
          </section>
        ))}
        <EquilibriaPanel modelId={model.id} timeUnit={readTime(model.definition).unit} overrides={overrides} />
        <TippingPanel key={model.updated_at} model={model} overrides={overrides} />
      </div>
    </div>
  );
}
