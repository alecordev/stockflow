"use client";

import Link from "next/link";
import { isActive, type Run } from "@/lib/api";
import { formatPercent, plural } from "@/lib/format";
import { useRuns } from "@/lib/queries";

/** Header indicator that a run is in progress; links to it, or to the list if there are several. */
export function ActiveRuns() {
  const { data } = useRuns();
  const active = data?.filter(isActive) ?? [];
  const [first] = active;
  const label = first ? `${plural(active.length, "run")} in progress` : "";
  return (
    <>
      {/* Announces a change in the number of runs, but not every step of their progress. */}
      <span role="status" className="sr-only">
        {label}
      </span>
      {first && <Indicator href={active.length === 1 ? `/runs/${first.id}` : "/runs"} label={label} runs={active} />}
    </>
  );
}

function Indicator({ href, label, runs }: { href: string; label: string; runs: readonly Run[] }) {
  const progress = runs.reduce((sum, run) => sum + run.progress, 0) / runs.length;
  return (
    <Link
      href={href}
      aria-label={`${label}, ${formatPercent(progress)}`}
      className="relative flex h-9 items-center overflow-hidden rounded-md border border-line-strong bg-sunken px-3 text-sm font-semibold"
    >
      <span
        aria-hidden
        className="absolute inset-0 origin-left bg-water-fill transition-transform duration-500"
        style={{ transform: `scaleX(${progress})` }}
      />
      <span className="tabular relative">
        {plural(runs.length, "run")} <span className="hidden sm:inline">in progress, </span>
        {formatPercent(progress)}
      </span>
    </Link>
  );
}
