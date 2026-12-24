import type { NodeKind } from "@/lib/layout";

/** The symbols of the diagram; also used in lists and the legend so that a kind always looks the same. */
export function KindGlyph({ kind, className = "size-5" }: { kind: NodeKind; className?: string }) {
  const stroke = { fill: "var(--panel)", stroke: "var(--ink)", strokeWidth: 1.8, strokeLinejoin: "round" as const };
  return (
    <svg viewBox="0 0 24 24" aria-hidden className={`shrink-0 ${className}`}>
      {kind === "stock" && (
        <>
          <rect x="2" y="5" width="20" height="14" rx="1.5" {...stroke} />
          <path d="M3 13h18v5H3z" fill="var(--water)" />
        </>
      )}
      {kind === "flow" && <path d="M3 5v14L21 5v14z" {...stroke} fill="var(--water)" />}
      {kind === "auxiliary" && <circle cx="12" cy="12" r="8" {...stroke} />}
      {kind === "constant" && <path d="M12 3l9 9-9 9-9-9z" {...stroke} />}
      {kind === "lookup" && (
        <>
          <rect x="3" y="3" width="18" height="18" rx="1.5" {...stroke} />
          <path d="M6 17c7 0 5-10 12-10" fill="none" stroke="var(--water)" strokeWidth="2" strokeLinecap="round" />
        </>
      )}
      {kind === "data" && (
        <>
          <rect x="3" y="3" width="18" height="18" rx="1.5" {...stroke} />
          <path d="M7 17v-5M12 17V7M17 17v-7" stroke="var(--water)" strokeWidth="2.2" strokeLinecap="round" />
        </>
      )}
      {kind === "module" && (
        <>
          <path d="M7 3h14v14H7z" {...stroke} />
          <path d="M3 7h14v14H3z" {...stroke} />
          <path d="M6 14h8v4H6z" fill="var(--water)" />
        </>
      )}
      {kind === "agent" && (
        <>
          <circle cx="16" cy="8" r="3" {...stroke} />
          <path d="M11.500 20a4.500 6 0 0 1 9 0z" {...stroke} />
          <circle cx="8.500" cy="8.500" r="3.500" {...stroke} />
          <path d="M3 21a5.500 7 0 0 1 11 0z" {...stroke} fill="var(--water)" />
        </>
      )}
      {kind === "process" && (
        <>
          <path d="M2 7h8l4 5-4 5H2l3-5z" {...stroke} />
          <path d="M13 7h5l4 5-4 5h-5l3.500-5z" {...stroke} fill="var(--water)" />
        </>
      )}
      {kind === "cloud" && <path d="M7 19a5 5 0 0 1-.5-10A6 6 0 0 1 18 9.500 4.800 4.800 0 0 1 17.500 19z" {...stroke} />}
    </svg>
  );
}

export const KIND_NAMES: Record<Exclude<NodeKind, "cloud">, { one: string; many: string }> = {
  stock: { one: "Stock", many: "Stocks" },
  flow: { one: "Flow", many: "Flows" },
  auxiliary: { one: "Auxiliary", many: "Auxiliaries" },
  constant: { one: "Constant", many: "Constants" },
  lookup: { one: "Table function", many: "Table functions" },
  data: { one: "Data series", many: "Data series" },
  module: { one: "Module", many: "Modules" },
  agent: { one: "Agents", many: "Agents" },
  process: { one: "Process", many: "Processes" },
};
