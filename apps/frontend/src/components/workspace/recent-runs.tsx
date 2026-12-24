"use client";

import Link from "next/link";
import { useNow } from "@/lib/hooks";
import { formatRelativeTime } from "@/lib/format";
import { useModelRuns } from "@/lib/queries";
import { runName, StatusBadge } from "../runs/run-status";

export function RecentRuns({ modelId }: { modelId: string }) {
  const runs = useModelRuns(modelId);
  const now = useNow();
  if (!runs.data || runs.data.length === 0) return null;
  return (
    <section aria-label="Recent runs" className="p-4">
      <h2 className="mb-1 text-[0.9375rem]">Recent runs</h2>
      <ul>
        {runs.data.slice(0, 5).map((run) => (
          <li key={run.id}>
            <Link
              href={`/runs/${encodeURIComponent(run.id)}`}
              className="-mx-2 flex items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-ink/8"
            >
              <span className="min-w-0 flex-1 truncate">{runName(run)}</span>
              <StatusBadge run={run} />
              <span className="text-xs text-muted">{formatRelativeTime(run.created_at, now)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
