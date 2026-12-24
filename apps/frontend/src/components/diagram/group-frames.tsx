import { ViewportPortal } from "@xyflow/react";
import type { DiagramGroup } from "./build";
import type { DiagramNode } from "./nodes";

const PADDING = 22;

/** Dashed frames around the variables of modules, populations and processes. */
export function GroupFrames({ groups, nodes }: { groups: readonly DiagramGroup[]; nodes: readonly DiagramNode[] }) {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  return (
    <ViewportPortal>
      {groups.map((group) => {
        const members = group.members.flatMap((id) => byId.get(id) ?? []);
        if (members.length === 0) return null;
        const left = Math.min(...members.map((node) => node.position.x - node.data.width / 2)) - PADDING;
        const right = Math.max(...members.map((node) => node.position.x + node.data.width / 2)) + PADDING;
        const top = Math.min(...members.map((node) => node.position.y - node.data.height / 2)) - PADDING - 18;
        const bottom = Math.max(...members.map((node) => node.position.y + node.data.height / 2)) + PADDING;
        return (
          <div
            key={group.id}
            className="pointer-events-none absolute -z-10 rounded-xl border-2 border-dashed border-line-strong/70 bg-ink/3 px-2.5 py-1 text-[13px] font-semibold text-muted"
            style={{ transform: `translate(${left}px, ${top}px)`, width: right - left, height: bottom - top }}
          >
            {group.label}
          </div>
        );
      })}
    </ViewportPortal>
  );
}
