"use client";

import { useState } from "react";
import type { Run } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { useNow } from "@/lib/hooks";
import { useRuns } from "@/lib/queries";
import { findRuns } from "@/lib/stories";
import { runName } from "../runs/run-status";
import { Button, ButtonLink } from "../ui/button";
import { LoadError, Loading } from "../ui/feedback";
import { TextInput } from "../ui/field";

const LONGEST = 30;

/** Chooses a finished simulation by the name of its model or its own. */
export function RunPicker({ run, onPick }: { run: Run | undefined; onPick: (run: Run) => void }) {
  const [open, setOpen] = useState(run === undefined);
  const now = useNow();
  if (run && !open) {
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
        <span className="text-muted">Shows</span>
        <span className="font-semibold">
          {run.model_title}, {runName(run)}
        </span>
        <span className="text-muted">{formatRelativeTime(run.created_at, now)}</span>
        <Button size="sm" onClick={() => setOpen(true)}>
          Choose another run
        </Button>
      </div>
    );
  }
  return (
    <Choices
      current={run?.id}
      now={now}
      onPick={(next) => {
        onPick(next);
        setOpen(false);
      }}
      onCancel={run ? () => setOpen(false) : null}
    />
  );
}

function Choices({ current, now, onPick, onCancel }: { current: string | undefined; now: number; onPick: (run: Run) => void; onCancel: (() => void) | null }) {
  const runs = useRuns();
  const [text, setText] = useState("");
  if (runs.isPending) return <Loading what="runs" />;
  if (runs.isError) return <LoadError what="the runs" error={runs.error} onRetry={() => void runs.refetch()} />;
  const all = findRuns(runs.data, "");
  if (all.length === 0) {
    return (
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <p className="text-muted">There is no finished simulation to show yet. Run a model first.</p>
        <ButtonLink size="sm" href="/">
          Choose a model
        </ButtonLink>
      </div>
    );
  }
  const found = findRuns(runs.data, text);
  return (
    <div role="group" aria-label="Choose a run" className="flex flex-col gap-2 text-sm">
      <div className="flex gap-2">
        <TextInput type="search" aria-label="Find a run" placeholder="Find a run by model or name" value={text} onChange={(event) => setText(event.target.value)} />
        {onCancel && <Button className="!h-9" onClick={onCancel}>Cancel</Button>}
      </div>
      <ul className="max-h-56 divide-y divide-line overflow-y-auto rounded-md border border-line">
        {found.slice(0, LONGEST).map((run) => (
          <li key={run.id}>
            <button
              type="button"
              aria-current={run.id === current || undefined}
              onClick={() => onPick(run)}
              className="flex w-full flex-wrap items-baseline gap-x-3 px-3 py-2 text-left hover:bg-ink/8 aria-[current]:bg-sunken"
            >
              <span className="font-semibold">{run.model_title}</span>
              <span className="mr-auto">{runName(run)}</span>
              <span className="text-muted">{formatRelativeTime(run.created_at, now)}</span>
            </button>
          </li>
        ))}
        {found.length === 0 && <li className="px-3 py-2 text-muted">No finished simulation has this name.</li>}
      </ul>
      {found.length > LONGEST && <p className="text-muted">Type more of the name to see the other {found.length - LONGEST}.</p>}
    </div>
  );
}
