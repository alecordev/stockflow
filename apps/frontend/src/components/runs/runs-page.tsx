"use client";

import { ChartLine, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { isActive, type Run } from "@/lib/api";
import { comparable, MAX_COMPARED, writeComparison } from "@/lib/compare";
import { formatDuration, formatRelativeTime } from "@/lib/format";
import { useNow } from "@/lib/hooks";
import { useCancelRun, useDeleteRun, useRuns } from "@/lib/queries";
import { Button, ButtonLink } from "../ui/button";
import { ConfirmDialog } from "../ui/confirm-dialog";
import { Empty, LoadError, Loading, Notice } from "../ui/feedback";
import { Select } from "../ui/field";
import { KIND_LABELS, runName, StatusBadge } from "./run-status";

export function RunsPage() {
  const runs = useRuns();
  const [model, setModel] = useState("");
  const now = useNow(10_000);
  const cancel = useCancelRun();
  const remove = useDeleteRun();
  const [doomed, setDoomed] = useState<Run | null>(null);
  const [picked, setPicked] = useState<readonly string[]>([]);

  const models = new Map(runs.data?.map((run) => [run.model_id, run.model_title]));
  const chosen = picked.filter((id) => runs.data?.some((run) => run.id === id));
  const pick = (id: string) => setPicked(chosen.includes(id) ? chosen.filter((other) => other !== id) : [...chosen, id]);
  const shown = runs.data?.filter((run) => !model || run.model_id === model) ?? [];

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5 px-4 py-6 sm:px-6 sm:py-8">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto">Runs</h1>
        {models.size > 1 && (
          <Select aria-label="Show runs of" className="!w-auto max-w-full" value={model} onChange={(event) => setModel(event.target.value)}>
            <option value="">All models</option>
            {[...models].map(([id, title]) => (
              <option key={id} value={id}>
                {title}
              </option>
            ))}
          </Select>
        )}
        {chosen.length >= 2 ? (
          <ButtonLink variant="primary" href={`/compare?${writeComparison({ runs: chosen.map((id) => ({ id })), variables: [] })}`}>
            <ChartLine aria-hidden className="size-4" /> Compare {chosen.length} runs
          </ButtonLink>
        ) : (
          shown.filter(comparable).length >= 2 && (
            <p className="text-sm text-muted">Tick two to {MAX_COMPARED} runs to compare them</p>
          )
        )}
      </header>
      {cancel.isError && <Notice tone="bad">The run was not cancelled. {cancel.error.message}</Notice>}
      {runs.isPending && <Loading what="runs" />}
      {runs.isError && <LoadError what="the runs" error={runs.error} onRetry={() => void runs.refetch()} />}
      {runs.isSuccess && runs.data.length === 0 && (
        <Empty title="No runs yet">
          <p className="text-muted">Open a model and press Run simulation. The run shows up here and keeps going if you leave.</p>
          <ButtonLink href="/">Choose a model</ButtonLink>
        </Empty>
      )}
      {shown.length > 0 && (
        <ul className="divide-y divide-line rounded-lg border border-line bg-panel">
          {shown.map((run) => (
            <RunRow
              key={run.id}
              run={run}
              now={now}
              picked={chosen.includes(run.id)}
              onPick={comparable(run) && (chosen.includes(run.id) || chosen.length < MAX_COMPARED) ? () => pick(run.id) : null}
              onCancel={() => cancel.mutate(run.id)}
              onDelete={() => setDoomed(run)}
            />
          ))}
        </ul>
      )}
      {doomed && (
        <ConfirmDialog
          title="Delete this run?"
          body={`The results of ${doomed.model_title} from ${formatRelativeTime(doomed.created_at, now)} are removed. The model stays.`}
          action="Delete run"
          busy={remove.isPending}
          error={remove.error?.message}
          onConfirm={() => remove.mutate(doomed.id, { onSuccess: () => setDoomed(null) })}
          onClose={() => {
            remove.reset();
            setDoomed(null);
          }}
        />
      )}
    </div>
  );
}

function RunRow({
  run,
  now,
  picked,
  onPick,
  onCancel,
  onDelete,
}: {
  run: Run;
  now: number;
  picked: boolean;
  /** Null when the run cannot join the comparison. */
  onPick: (() => void) | null;
  onCancel: () => void;
  onDelete: () => void;
}) {
  const active = isActive(run);
  const name = runName(run);
  const kind = KIND_LABELS[run.kind];
  return (
    <li className="relative grid grid-cols-[1.25rem_minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 px-4 py-3 hover:bg-sunken sm:grid-cols-[1.25rem_minmax(0,1fr)_7rem_5rem_7rem_2.5rem]">
      <input
        type="checkbox"
        className="relative z-10 size-4 accent-ink disabled:opacity-30 max-sm:row-span-2"
        aria-label={`Compare ${run.model_title}, ${name}, ${formatRelativeTime(run.created_at, now)}`}
        checked={picked}
        disabled={onPick === null}
        onChange={() => onPick?.()}
      />
      <div className="min-w-0">
        <Link href={`/runs/${encodeURIComponent(run.id)}`} className="font-semibold after:absolute after:inset-0">
          {run.model_title}
        </Link>
        <p className="truncate text-sm text-muted">{name === kind ? kind : `${kind}, ${name}`}</p>
      </div>
      <StatusBadge run={run} />
      <span className="tabular text-sm text-muted max-sm:hidden">{formatDuration(run.duration_ms)}</span>
      <span className="text-sm text-muted">{formatRelativeTime(run.created_at, now)}</span>
      <Button
        variant="quiet"
        size="icon"
        className="relative z-10 justify-self-end"
        aria-label={`${active ? "Cancel" : "Delete"} run of ${run.model_title}`}
        title={active ? "Cancel run" : "Delete run"}
        onClick={active ? onCancel : onDelete}
      >
        {active ? <X aria-hidden className="size-4" /> : <Trash2 aria-hidden className="size-4" />}
      </Button>
      {active && (
        <span aria-hidden className="absolute inset-x-0 bottom-0 h-0.5 origin-left bg-water" style={{ transform: `scaleX(${run.progress})` }} />
      )}
    </li>
  );
}
