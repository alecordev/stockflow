"use client";

import type { Sobol } from "@/lib/api";
import type { ChartTheme } from "@/lib/chart-theme";
import { formatPercent } from "@/lib/format";
import type { LabelLookup } from "@/lib/names";
import { ChartCard, DataTable } from "../charts/chart-card";

const MEASURES = [
  { value: "first", low: "first_low", high: "first_high", label: "Alone" },
  { value: "total", low: "total_low", high: "total_high", label: "With interactions" },
] as const;

const inside = (share: number) => Math.min(1, Math.max(0, share)) * 100;

/** Shares of the variance due to each constant, with their 95% intervals. */
export function SobolBars({ shares, labels, theme }: { shares: Record<string, Sobol>; labels: LabelLookup; theme: ChartTheme }) {
  const rows = Object.entries(shares).sort(([, a], [, b]) => b.total - a.total);
  return (
    <ChartCard
      title="What causes the spread"
      unit="share of the variance"
      table={() => (
        <DataTable
          caption="Shares of the variance with 95% intervals"
          columns={["Constant", "Alone", "95% interval", "With interactions", "95% interval"]}
          rows={rows.map(([id, share]) => [
            labels(id).label,
            ...MEASURES.flatMap(({ value, low, high }) => [
              formatPercent(share[value]),
              `${formatPercent(share[low])} to ${formatPercent(share[high])}`,
            ]),
          ])}
        />
      )}
    >
      <ul className="flex flex-wrap gap-x-4 text-sm text-muted">
        {MEASURES.map((measure, slot) => (
          <li key={measure.value} className="flex items-center gap-2">
            <span aria-hidden className="size-3 rounded-[3px]" style={{ background: theme.series[slot] }} />
            {measure.label}
          </li>
        ))}
        <li className="flex items-center gap-2">
          <span aria-hidden className="h-0.5 w-4 bg-ink" /> 95% interval
        </li>
      </ul>
      <ul className="mt-2 flex flex-col gap-4">
        {rows.map(([id, share]) => (
          <li key={id}>
            <p className="text-sm">{labels(id).label}</p>
            {MEASURES.map(({ value, low, high, label }, slot) => (
              <div
                key={value}
                className="mt-1 grid grid-cols-[minmax(0,1fr)_3rem] items-center gap-2"
                title={`${label}: ${formatPercent(share[value])}, 95% interval ${formatPercent(share[low])} to ${formatPercent(share[high])}`}
              >
                <span aria-hidden className="relative h-3.5 rounded-[3px] bg-sunken">
                  <span
                    className="absolute inset-y-0 left-0 rounded-r-[4px]"
                    style={{ width: `${inside(share[value])}%`, background: theme.series[slot] }}
                  />
                  <span
                    className="absolute top-1/2 h-0.5 -translate-y-1/2 bg-ink"
                    style={{ left: `${inside(share[low])}%`, width: `${inside(share[high]) - inside(share[low])}%` }}
                  />
                </span>
                <span className="tabular text-right text-sm">
                  <span className="sr-only">{label}: </span>
                  {formatPercent(share[value])}
                </span>
              </div>
            ))}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-sm text-muted">
        A constant whose share grows with interactions matters mainly together with others.
      </p>
    </ChartCard>
  );
}
