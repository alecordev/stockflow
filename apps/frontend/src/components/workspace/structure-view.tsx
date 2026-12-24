"use client";

import { Pencil } from "lucide-react";
import { useMemo, useState } from "react";
import type { ModelDetail } from "@/lib/api";
import { useGraph } from "@/lib/queries";
import { computedVariables, readRules } from "@/lib/rules";
import { readGroups } from "@/lib/structure";
import { Diagram } from "../diagram/diagram";
import { LoopList } from "../diagram/loop-list";
import { RuleList } from "../rules/rule-list";
import { Button } from "../ui/button";
import { LoadError, Loading } from "../ui/feedback";
import { Segmented } from "../ui/segmented";
import { VariableList } from "./variable-list";

/** The stock-and-flow diagram next to the variables and feedback loops it is made of. */
export function StructureView({ model, unsaved, onEdit }: { model: ModelDetail; unsaved: boolean; onEdit: () => void }) {
  const groups = useMemo(() => readGroups(model.definition), [model.definition]);
  const graph = useGraph(model.id);
  const [tab, setTab] = useState<"variables" | "loops" | "rules">("variables");
  const [selected, setSelected] = useState<string | null>(null);
  const [pinned, setPinned] = useState<number | null>(null);
  const [preview, setPreview] = useState<number | null>(null);

  const rules = useMemo(() => readRules(model.definition), [model.definition]);
  const notes = useMemo(() => {
    const names = new Map(rules.map((rule) => [rule.id, `“${rule.label}”`]));
    return new Map(
      computedVariables(model.definition).map(({ id, rules: owners }) => [
        id,
        `Computed from the rule${owners.length > 1 ? "s" : ""} ${owners.map((owner) => names.get(owner)).join(" and ")}.`,
      ]),
    );
  }, [model.definition, rules]);

  if (graph.isPending) return <Loading what="diagram" />;
  if (graph.isError) {
    return (
      <div className="p-6">
        <LoadError what="the diagram" error={graph.error} onRetry={() => void graph.refetch()} />
      </div>
    );
  }
  const active = preview ?? pinned;
  const loop = active === null ? null : (graph.data.loops[active]?.nodes ?? null);
  return (
    <div className="grid min-h-0 flex-1 md:grid-cols-[17rem_minmax(0,1fr)] md:grid-rows-[minmax(0,1fr)]">
      <div className="flex min-h-0 flex-col border-line bg-panel max-md:order-2 max-md:max-h-96 max-md:border-t md:border-r">
        <div className="border-b border-line p-2">
          <Segmented
            label="List"
            stretch
            value={tab}
            onChange={setTab}
            options={
              // Three names and their counts do not fit side by side.
              rules.length > 0
                ? [
                    { value: "variables", label: "Variables" },
                    { value: "loops", label: "Loops" },
                    { value: "rules", label: "Rules" },
                  ]
                : [
                    { value: "variables", label: `Variables ${graph.data.nodes.length}` },
                    { value: "loops", label: `Loops ${graph.data.loops.length}` },
                  ]
            }
          />
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {tab === "variables" && <VariableList graph={graph.data} notes={notes} selected={selected} onSelect={setSelected} />}
          {tab === "rules" && (
            <div className="p-3">
              <RuleList
                definition={model.definition}
                selected={selected}
                onSelect={(id) => {
                  setPinned(null);
                  setSelected(id === selected ? null : id);
                }}
              />
            </div>
          )}
          {tab === "loops" && (
            <LoopList graph={graph.data} pinned={pinned} onPreview={setPreview} onPin={setPinned} />
          )}
        </div>
      </div>
      <div className="relative min-h-0 max-md:h-[60dvh]">
        <Button
          size="sm"
          className="!absolute top-3 right-3 z-10 shadow-sm shadow-black/10"
          disabled={unsaved}
          title={unsaved ? "Save or discard your changes in the source first" : undefined}
          onClick={onEdit}
        >
          <Pencil aria-hidden className="size-4" /> Edit diagram
        </Button>
        <Diagram
          key={graph.dataUpdatedAt}
          graph={graph.data}
          groups={groups}
          loop={loop}
          selected={selected}
          onSelect={(id) => {
            setSelected(id);
            if (id) setTab("variables");
          }}
          label={`Stock and flow diagram of ${model.title}`}
        />
      </div>
    </div>
  );
}
