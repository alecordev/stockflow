import type { Graph } from "@/lib/api";
import { influenceCurve, layoutGraph, roundedPath, routePipe } from "@/lib/layout";

/** Small unlabelled drawing of a model's structure, used as its picture in the library. */
export function Schematic({ graph }: { graph: Graph }) {
  const { nodes, pipes } = layoutGraph(graph);
  if (nodes.length === 0) return null;
  const placed = new Map(nodes.map((node) => [node.id, node]));
  const left = Math.min(...nodes.map((node) => node.x - node.width / 2));
  const right = Math.max(...nodes.map((node) => node.x + node.width / 2));
  const top = Math.min(...nodes.map((node) => node.y - node.height / 2));
  const bottom = Math.max(...nodes.map((node) => node.y + node.height / 2));
  // A minimum extent keeps symbols of small models from becoming huge.
  const width = Math.max(right - left + 40, 620);
  const height = Math.max(bottom - top + 40, 300);
  const viewBox = `${(left + right - width) / 2} ${(top + bottom - height) / 2} ${width} ${height}`;
  return (
    <svg viewBox={viewBox} aria-hidden className="size-full" fill="none">
      {graph.edges.map((edge) => {
        const from = placed.get(edge.source);
        const to = placed.get(edge.target);
        if (edge.type !== "influence" || !from || !to) return null;
        return (
          <path
            key={`${edge.source}>${edge.target}`}
            d={influenceCurve(from, to).path}
            stroke="var(--line-strong)"
            strokeWidth={1.5}
            opacity={0.7}
          />
        );
      })}
      {pipes.map((pipe) => (
        <path
          key={pipe.id}
          d={roundedPath(routePipe(placed.get(pipe.flow)!, placed.get(pipe.end)!))}
          stroke="var(--water)"
          strokeWidth={8}
        />
      ))}
      {nodes.map(({ id, kind, x, y, width: w, height: h }) => {
        if (kind === "stock") {
          return (
            <g key={id}>
              <rect x={x - w / 2} y={y - h / 2} width={w} height={h} rx={4} fill="var(--panel)" />
              <rect x={x - w / 2} y={y} width={w} height={h / 2} fill="var(--water-fill)" />
              <rect x={x - w / 2} y={y - h / 2} width={w} height={h} rx={4} stroke="var(--ink)" strokeWidth={4} />
            </g>
          );
        }
        if (kind === "flow") {
          return (
            <path
              key={id}
              d={`M${x - 15},${y - 12}v24L${x + 15},${y - 12}v24z`}
              fill="var(--panel)"
              stroke="var(--ink)"
              strokeWidth={3}
            />
          );
        }
        if (kind === "cloud") return <circle key={id} cx={x} cy={y} r={11} fill="var(--line)" />;
        return <circle key={id} cx={x} cy={y} r={7} fill="var(--panel)" stroke="var(--ink)" strokeWidth={2.5} />;
      })}
    </svg>
  );
}
