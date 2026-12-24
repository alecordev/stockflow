"use client";

import { ChartLine, Table2 } from "lucide-react";
import { useState } from "react";
import { Button } from "../ui/button";

/** Frame of a chart: title, unit, a switch to the table view and an optional menu. */
export function ChartCard({
  title,
  unit,
  menu,
  table,
  children,
}: {
  title: string;
  unit?: string;
  menu?: React.ReactNode;
  table: () => React.ReactNode;
  children: React.ReactNode;
}) {
  const [asTable, setAsTable] = useState(false);
  const action = asTable ? "Show chart" : "Show table";
  return (
    <section aria-label={title} className="flex min-w-0 flex-col gap-1 rounded-lg border border-line bg-panel p-4 pb-3">
      <header className="flex min-h-8 items-start gap-2">
        <h3 className="min-w-0 flex-1 pt-1">
          {title}
          {unit && <span className="ml-2 font-normal text-muted">{unit}</span>}
        </h3>
        <Button
          variant="quiet"
          size="icon"
          className="size-8"
          aria-label={`${action}: ${title}`}
          title={action}
          onClick={() => setAsTable((value) => !value)}
        >
          {asTable ? <ChartLine aria-hidden className="size-4" /> : <Table2 aria-hidden className="size-4" />}
        </Button>
        {menu}
      </header>
      {asTable ? table() : children}
    </section>
  );
}

export function DataTable({
  caption,
  columns,
  rows,
  className = "max-h-80",
}: {
  caption: string;
  columns: readonly string[];
  rows: readonly (readonly string[])[];
  className?: string;
}) {
  return (
    <div className={`overflow-auto ${className}`} tabIndex={0} role="region" aria-label={caption}>
      <table className="w-full text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="sticky top-0 bg-panel">
          <tr>
            {columns.map((column, index) => (
              <th
                key={column + index}
                scope="col"
                className={`border-b border-line-strong px-2 py-1.5 font-semibold ${index === 0 ? "text-left" : "text-right"}`}
              >
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="tabular">
          {rows.map((row, index) => (
            <tr key={index} className="border-b border-line last:border-0">
              {row.map((cell, column) =>
                column === 0 ? (
                  <th key={column} scope="row" className="px-2 py-1 text-left font-normal">
                    {cell}
                  </th>
                ) : (
                  <td key={column} className="px-2 py-1 text-right">
                    {cell}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** At most `limit` evenly spaced row numbers, always with the first and the last. */
export function sampleRows(length: number, limit = 60): number[] {
  if (length <= limit) return Array.from({ length }, (_, index) => index);
  return Array.from({ length: limit }, (_, index) => Math.round((index * (length - 1)) / (limit - 1)));
}
