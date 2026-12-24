export type TooltipRow = { color: string | null; value: string; name: string };

/** Tooltip body built with textContent, because names come from model files. */
export function tooltipBody(title: string, rows: readonly TooltipRow[]): HTMLElement {
  const root = document.createElement("div");
  root.style.cssText = "display:grid;grid-template-columns:auto auto 1fr;gap:3px 8px;align-items:center";
  const heading = document.createElement("div");
  heading.style.cssText = "grid-column:1/-1;color:var(--muted)";
  heading.textContent = title;
  root.append(heading);
  for (const row of rows) {
    const key = document.createElement("span");
    key.style.cssText = `width:12px;height:3px;border-radius:2px;background:${row.color ?? "transparent"}`;
    const value = document.createElement("strong");
    value.style.cssText = "text-align:right;font-variant-numeric:tabular-nums";
    value.textContent = row.value;
    const name = document.createElement("span");
    name.style.cssText = "color:var(--muted)";
    name.textContent = row.name;
    root.append(key, value, name);
  }
  return root;
}
