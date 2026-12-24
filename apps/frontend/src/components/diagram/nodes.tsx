"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { useCallback, useContext } from "react";
import type { NodeKind } from "@/lib/layout";
import { AnimatorContext } from "./animator";
import { KindGlyph } from "./glyphs";

export type DiagramNodeData = {
  label: string;
  kind: NodeKind;
  width: number;
  height: number;
  vertical: boolean;
  hasSeries: boolean;
  /** Set in the editor when the check of the model found a problem here. */
  alert?: "error" | "warning";
};
export type DiagramNode = Node<DiagramNodeData>;

function Handles() {
  return (
    <>
      <Handle type="target" position={Position.Top} isConnectable={false} />
      <Handle type="source" position={Position.Top} isConnectable={false} />
    </>
  );
}

function Alert({ alert }: { alert: DiagramNodeData["alert"] }) {
  if (!alert) return null;
  const color = alert === "error" ? "bg-bad" : "bg-warn";
  return (
    <span aria-hidden className={`absolute -top-2 -right-2 z-10 flex size-4 items-center justify-center rounded-full text-[11px] font-bold text-panel ${color}`}>
      !
    </span>
  );
}

function Readout({ id, className = "" }: { id: string; className?: string }) {
  const animator = useContext(AnimatorContext);
  const ref = useCallback((element: HTMLSpanElement) => animator?.registerReadout(id, element), [animator, id]);
  if (!animator) return null;
  return <span ref={ref} className={`tabular block font-semibold ${className}`} />;
}

export function StockNode({ id, data, selected }: NodeProps<DiagramNode>) {
  const animator = useContext(AnimatorContext);
  const level = useCallback((element: HTMLSpanElement) => animator?.registerLevel(id, element), [animator, id]);
  return (
    <div className="relative">
    <Alert alert={data.alert} />
    <div
      style={{ width: data.width, height: data.height }}
      className={`relative flex flex-col items-center justify-center overflow-hidden rounded-[3px] border-2 bg-panel px-2 text-center text-[13px] leading-tight font-semibold [font-stretch:88%] ${selected ? "border-dye" : "border-ink"}`}
    >
      {animator && data.hasSeries && (
        <span
          ref={level}
          aria-hidden
          className="absolute inset-0 border-t-2 border-water bg-water-fill"
          style={{ transform: "translateY(100%)" }}
        />
      )}
      <span className="relative line-clamp-2 [text-shadow:0_0_3px_var(--panel),0_0_3px_var(--panel)]">{data.label}</span>
      <span className="relative">{data.hasSeries && <Readout id={id} className="mt-0.5 text-[13px]" />}</span>
      <Handles />
    </div>
    </div>
  );
}

/** Flows, auxiliaries, constants, table functions and data: a symbol with its name below. */
export function SymbolNode({ id, data, selected }: NodeProps<DiagramNode>) {
  const isFlow = data.kind === "flow";
  const glyph = isFlow ? "h-6 w-8" : "size-[22px]";
  return (
    <div
      style={{ width: data.width, height: data.height, paddingTop: isFlow ? data.height / 2 - 12 : 0 }}
      className="relative flex flex-col items-center text-center text-[12px] leading-[14px] [font-stretch:86%]"
    >
      <span className="absolute left-1/2 ml-1.5" style={{ top: isFlow ? data.height / 2 - 14 : 0 }}>
        <Alert alert={data.alert} />
      </span>
      <KindGlyph
        kind={data.kind}
        className={`${glyph} ${data.vertical ? "rotate-90" : ""} ${selected ? "rounded-sm outline-2 outline-offset-2 outline-dye" : ""}`}
      />
      <span className="mt-0.5 line-clamp-3 w-max shrink-0 max-w-[116px] rounded-sm bg-panel/85 px-0.5">{data.label}</span>
      {data.hasSeries && <Readout id={id} className="rounded-sm bg-panel/85 px-0.5 text-water" />}
      <Handles />
    </div>
  );
}

/** A module, population or process as one box, in the editor. */
export function PartNode({ data, selected }: NodeProps<DiagramNode>) {
  return (
    <div className="relative">
      <Alert alert={data.alert} />
      <div
        style={{ width: data.width, height: data.height }}
        className={`flex items-center gap-2 rounded-lg border-2 border-double bg-panel px-2.5 text-[13px] leading-tight font-semibold outline outline-offset-2 [font-stretch:88%] ${selected ? "border-dye outline-dye" : "border-ink outline-line-strong"}`}
      >
        <KindGlyph kind={data.kind} className="size-6" />
        <span className="line-clamp-2 min-w-0">{data.label}</span>
        <Handles />
      </div>
    </div>
  );
}

export function CloudNode({ data }: NodeProps<DiagramNode>) {
  return (
    <div style={{ width: data.width, height: data.height }} className="flex items-center justify-center opacity-70">
      <KindGlyph kind="cloud" className="size-9" />
      <Handles />
    </div>
  );
}

export const nodeTypes = { stock: StockNode, symbol: SymbolNode, cloud: CloudNode, part: PartNode };
