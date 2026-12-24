"use client";

import { useState } from "react";
import type { Dataset, Stats } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { LabelLookup } from "@/lib/names";
import { DataTable } from "../charts/chart-card";
import { SearchInput } from "../ui/field";

const COLUMNS: { key: keyof Stats; label: string }[] = [
  { key: "initial", label: "Start" },
  { key: "final", label: "End" },
  { key: "min", label: "Min" },
  { key: "max", label: "Max" },
  { key: "mean", label: "Mean" },
];

export function SummaryTable({ datasets, labels }: { datasets: readonly Dataset[]; labels: LabelLookup }) {
  const [text, setText] = useState("");
  const [first] = datasets;
  if (!first) return null;
  const several = datasets.length > 1;
  const wanted = text.trim().toLowerCase();
  const names = Object.keys(first.summary).filter((name) =>
    `${labels(name).label} ${name}`.toLowerCase().includes(wanted),
  );
  const rows = names.flatMap((name) =>
    datasets.map((dataset) => {
      const { label, unit } = labels(name);
      const stats = dataset.summary[name];
      return [
        unit ? `${label} (${unit})` : label,
        ...(several ? [dataset.title] : []),
        ...COLUMNS.map(({ key }) => formatNumber(stats?.[key])),
      ];
    }),
  );
  return (
    <section aria-labelledby="summary" className="flex flex-col gap-3 rounded-lg border border-line bg-panel p-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="summary" className="mr-auto">
          Summary
        </h2>
        <SearchInput onSearch={setText} aria-label="Find in the summary" placeholder="Find a variable" className="max-w-56" />
      </div>
      {rows.length > 0 ? (
        <DataTable
          caption="Summary statistics per variable"
          columns={["Variable", ...(several ? ["Scenario"] : []), ...COLUMNS.map(({ label }) => label)]}
          rows={rows}
          className="max-h-[28rem]"
        />
      ) : (
        <p className="text-sm text-muted">No variable has this name.</p>
      )}
    </section>
  );
}
