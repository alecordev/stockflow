"use client";

import type { ChartTheme } from "@/lib/chart-theme";
import type { ChartKind } from "@/lib/api";
import type { PanelSeries } from "@/lib/panels";
import { colorOf } from "./options";

/** Legend with live values; each entry switches its series on and off. */
export function Legend({
  series,
  kind,
  hidden,
  theme,
  onToggle,
  registerValue,
}: {
  series: readonly PanelSeries[];
  kind: ChartKind;
  hidden: ReadonlySet<string>;
  theme: ChartTheme;
  onToggle: (key: string) => void;
  registerValue: (key: string, element: HTMLElement | null) => void;
}) {
  const single = series.length === 1;
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-0.5 text-sm">
      {series.map((item) => {
        const off = hidden.has(item.key);
        const swatch = kind === "line" || kind === "phase" ? "h-[3px] w-4 rounded-full" : "size-3 rounded-[3px]";
        const body = (
          <>
            <span aria-hidden className={swatch} style={{ background: off ? "var(--line-strong)" : colorOf(theme, item) }} />
            <span className={off ? "text-muted line-through" : "text-muted"}>{item.name}</span>
            <span
              ref={(element) => registerValue(item.key, element)}
              className={`tabular min-w-[5ch] font-semibold ${off ? "invisible" : ""}`}
            />
          </>
        );
        return (
          <li key={item.key}>
            {single ? (
              <span className="flex min-h-7 items-center gap-2">{body}</span>
            ) : (
              <button
                type="button"
                aria-pressed={!off}
                className="flex min-h-7 items-center gap-2 text-left"
                onClick={() => onToggle(item.key)}
              >
                {body}
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}
