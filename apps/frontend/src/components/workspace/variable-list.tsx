"use client";

import { useEffect, useRef, useState } from "react";
import type { Graph, GraphNode, Kind } from "@/lib/api";
import { KIND_NAMES, KindGlyph } from "../diagram/glyphs";
import { SearchInput } from "../ui/field";

const ORDER: Kind[] = ["stock", "flow", "auxiliary", "constant", "lookup", "data", "agent", "process"];

/** All variables by kind; the selected one opens to show its equation and notes. */
export function VariableList({
  graph,
  notes,
  selected,
  onSelect,
}: {
  graph: Graph;
  /** Remarks about some variables, by id. */
  notes?: ReadonlyMap<string, string>;
  selected: string | null;
  onSelect: (id: string | null) => void;
}) {
  const [text, setText] = useState("");
  const wanted = text.trim().toLowerCase();
  const found = graph.nodes.filter(
    (node) => node.id === selected || `${node.label} ${node.id}`.toLowerCase().includes(wanted),
  );
  return (
    <div className="flex flex-col gap-3 p-2">
      <SearchInput onSearch={setText} aria-label="Find a variable" placeholder="Find a variable" />
      {found.length === 0 && <p className="px-2 text-sm text-muted">No variable has this name.</p>}
      {ORDER.map((kind) => {
        const members = found.filter((node) => node.kind === kind);
        if (members.length === 0) return null;
        return (
          <section key={kind} aria-label={KIND_NAMES[kind].many}>
            <h3 className="px-2 pb-0.5 text-sm text-muted">{KIND_NAMES[kind].many}</h3>
            <ul>
              {members.map((node) => (
                <VariableRow
                  key={node.id}
                  node={node}
                  note={notes?.get(node.id)}
                  open={node.id === selected}
                  onToggle={() => onSelect(node.id === selected ? null : node.id)}
                />
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

function VariableRow({ node, note, open, onToggle }: { node: GraphNode; note?: string; open: boolean; onToggle: () => void }) {
  const row = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (open) row.current?.scrollIntoView({ block: "nearest" });
  }, [open]);
  return (
    <li ref={row} className={open ? "rounded-md bg-sunken outline outline-line-strong" : ""}>
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-ink/8"
      >
        <KindGlyph kind={node.kind} className="size-4" />
        <span className="min-w-0 flex-1 wrap-anywhere">{node.label}</span>
        {node.unit && <span className="max-w-[45%] truncate text-xs text-muted">{node.unit}</span>}
      </button>
      {open && (
        <div className="flex flex-col gap-1.5 px-2 pb-2.5 text-sm">
          {node.equation && (
            <pre className="overflow-x-auto rounded-sm bg-panel p-2 font-mono text-[12.5px] whitespace-pre-wrap wrap-anywhere">
              {node.equation}
            </pre>
          )}
          {node.doc && <p>{node.doc}</p>}
          {note && <p className="text-muted">{note}</p>}
          <p className="font-mono text-xs text-muted">{node.id}</p>
        </div>
      )}
    </li>
  );
}
