import { Ban, CircleAlert, CircleCheck, Clock, LoaderCircle } from "lucide-react";
import type { Run, RunKind, RunStatus } from "@/lib/api";
import { formatPercent } from "@/lib/format";
import { humanize } from "@/lib/names";

export const KIND_LABELS: Record<RunKind, string> = {
  simulate: "Simulation",
  sensitivity: "Sensitivity analysis",
  optimize: "Optimization",
  calibrate: "Calibration",
  policy: "Policy search",
  test: "Model tests",
  forecast: "Forecast check",
  discover: "Scenario discovery",
  information: "Value of information",
};

const STATUS: Record<RunStatus, { label: string; tone: string; Icon: typeof Ban }> = {
  queued: { label: "Queued", tone: "text-muted", Icon: Clock },
  running: { label: "Running", tone: "text-water", Icon: LoaderCircle },
  succeeded: { label: "Done", tone: "text-good", Icon: CircleCheck },
  failed: { label: "Failed", tone: "text-bad", Icon: CircleAlert },
  cancelled: { label: "Cancelled", tone: "text-muted", Icon: Ban },
};

export function runName(run: Run): string {
  const kind = KIND_LABELS[run.kind];
  // The server names a run after its kind when the request has no name.
  const generic = !run.name || kind.toLowerCase().startsWith(run.name.toLowerCase());
  return generic ? kind : humanize(run.name);
}

export function StatusBadge({ run }: { run: Pick<Run, "status" | "progress"> }) {
  const { label, tone, Icon } = STATUS[run.status];
  return (
    <span className={`tabular inline-flex items-center gap-1.5 text-sm font-semibold ${tone}`}>
      <Icon aria-hidden className={`size-4 ${run.status === "running" ? "animate-spin" : ""}`} />
      {run.status === "running" ? formatPercent(run.progress) : label}
    </span>
  );
}
