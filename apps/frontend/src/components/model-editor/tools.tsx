import { MousePointer2, Spline } from "lucide-react";
import type { NewKind } from "@/lib/model-edit";
import { KindGlyph } from "../diagram/glyphs";

export type Tool = "select" | "link" | NewKind;

export const TOOLS: { tool: Tool; label: string; key: string; icon: React.ReactNode; hint: string }[] = [
  {
    tool: "select",
    label: "Select",
    key: "v",
    icon: <MousePointer2 aria-hidden className="size-4" />,
    hint: "Select and move. Double-click an empty place to add something there.",
  },
  { tool: "stock", label: "Stock", key: "s", icon: <KindGlyph kind="stock" className="size-4" />, hint: "Press where the stock should go." },
  {
    tool: "flow",
    label: "Flow",
    key: "f",
    icon: <KindGlyph kind="flow" className="size-4" />,
    hint: "Drag from a stock or an empty place to a stock or an empty place.",
  },
  {
    tool: "auxiliary",
    label: "Auxiliary",
    key: "a",
    icon: <KindGlyph kind="auxiliary" className="size-4" />,
    hint: "Press where the auxiliary should go.",
  },
  {
    tool: "constant",
    label: "Constant",
    key: "c",
    icon: <KindGlyph kind="constant" className="size-4" />,
    hint: "Press where the constant should go.",
  },
  { tool: "lookup", label: "Table", key: "t", icon: <KindGlyph kind="lookup" className="size-4" />, hint: "Press where the table function should go." },
  {
    tool: "link",
    label: "Influence",
    key: "l",
    icon: <Spline aria-hidden className="size-4" />,
    hint: "Drag from a cause to the variable that it influences.",
  },
];

export function Palette({ tool, onTool, onAdd }: { tool: Tool; onTool: (tool: Tool) => void; onAdd: (kind: NewKind) => void }) {
  return (
    <div role="toolbar" aria-label="Tools" className="flex gap-0.5 overflow-x-auto">
      {TOOLS.map((item) => (
        <button
          key={item.tool}
          type="button"
          aria-pressed={tool === item.tool}
          title={`${item.label} (${item.key.toUpperCase()}). ${item.hint}`}
          onClick={(event) => {
            const kind = item.tool;
            // Pressed with the keyboard there is no place to point at: add in the middle at once.
            if (event.detail === 0 && kind !== "select" && kind !== "link") onAdd(kind);
            else onTool(kind);
          }}
          className={`flex h-9 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-sm font-semibold ${tool === item.tool ? "bg-water-fill outline outline-water" : "hover:bg-ink/8"}`}
        >
          {item.icon}
          <span className="max-xl:sr-only">{item.label}</span>
        </button>
      ))}
    </div>
  );
}
