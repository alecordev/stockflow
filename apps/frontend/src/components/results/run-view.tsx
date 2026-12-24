"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ApiError, isActive, type Run } from "@/lib/api";
import { formatDuration, formatPercent } from "@/lib/format";
import { useCancelRun, useResults, useRun } from "@/lib/queries";
import { canTell } from "@/lib/stories";
import { KIND_LABELS, runName, StatusBadge } from "../runs/run-status";
import { AddRun } from "../stories/add-to-story";
import { Button, ButtonLink } from "../ui/button";
import { LoadError, Loading, Notice } from "../ui/feedback";
import { DocumentError, DownloadMenu, useDocument } from "./download-menu";

const ResultView = dynamic(() => import("./result-view").then((module) => module.ResultView), {
  ssr: false,
  loading: () => <Loading what="results" className="flex-1" />,
});

export function RunView({ id }: { id: string }) {
  const run = useRun(id);
  if (run.isPending) return <Loading what="run" className="flex-1" />;
  if (run.isError) {
    const missing = run.error instanceof ApiError && run.error.status === 404;
    return (
      <div className="flex flex-col items-start gap-4 p-6">
        {missing ? (
          <>
            <h1>This run does not exist</h1>
            <ButtonLink href="/runs">Open the list of runs</ButtonLink>
          </>
        ) : (
          <LoadError what="the run" error={run.error} onRetry={() => void run.refetch()} />
        )}
      </div>
    );
  }
  return <LoadedRun run={run.data} />;
}

function LoadedRun({ run }: { run: Run }) {
  // Playback starts by itself only for a run that finished while this page was open.
  const [watched] = useState(isActive(run));
  const results = useResults(run.id, run.status === "succeeded");
  const model = `/models/${encodeURIComponent(run.model_id)}`;
  const name = runName(run);
  const kind = KIND_LABELS[run.kind];
  const report = useDocument(run);
  useEffect(() => {
    document.title = `Run of ${run.model_title}, Stockflow`;
  }, [run.model_title]);
  return (
    <>
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line bg-panel px-4 py-3 sm:px-6">
        <div className="mr-auto min-w-0">
          <h1 className="text-xl">
            <Link href={model} className="underline-offset-4 hover:underline">
              {run.model_title}
            </Link>
          </h1>
          <p className="text-sm text-muted">
            {name === kind ? kind : `${kind}, ${name}`}
            {run.duration_ms !== null && `, took ${formatDuration(run.duration_ms)}`}
          </p>
        </div>
        <StatusBadge run={run} />
        <ButtonLink href={model}>Open model</ButtonLink>
        {canTell(run) && <AddRun run={run} />}
        {run.status === "succeeded" && <DownloadMenu runId={run.id} work={report} />}
      </header>
      <DocumentError work={report} />
      {run.status !== "succeeded" && <Unfinished run={run} model={model} />}
      {results.isError && (
        <div className="p-6">
          <LoadError what="the results" error={results.error} onRetry={() => void results.refetch()} />
        </div>
      )}
      {run.status === "succeeded" && results.isPending && <Loading what="results" className="flex-1" />}
      {results.data && <ResultView run={run} result={results.data} autoPlay={watched} />}
    </>
  );
}

function Unfinished({ run, model }: { run: Run; model: string }) {
  const cancel = useCancelRun();
  if (isActive(run)) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-5 p-6 text-center">
        <Tank level={run.progress} />
        <div role="status">
          <p className="text-lg font-semibold">{run.status === "queued" ? "Waiting to start" : "Running"}</p>
          <p className="text-muted">You can leave this page. The run continues in the background.</p>
        </div>
        <Button disabled={cancel.isPending} onClick={() => cancel.mutate(run.id)}>
          {cancel.isPending ? "Cancelling" : "Cancel run"}
        </Button>
        {cancel.isError && <Notice tone="bad">The run was not cancelled. {cancel.error.message}</Notice>}
      </div>
    );
  }
  return (
    <div className="flex max-w-3xl flex-col items-start gap-4 p-6">
      {run.status === "failed" ? (
        <Notice tone="bad">
          <p className="font-semibold">The run failed</p>
          <p className="whitespace-pre-wrap">{run.error || run.message || "The server gave no reason."}</p>
        </Notice>
      ) : (
        <Notice tone="info">The run was cancelled, so there are no results.</Notice>
      )}
      <ButtonLink href={model}>Change settings and run again</ButtonLink>
    </div>
  );
}

/** Progress as the level of a stock. */
function Tank({ level }: { level: number }) {
  return (
    <div
      role="progressbar"
      aria-label="Progress"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(level * 100)}
      className="relative h-32 w-56 overflow-hidden rounded-[3px] border-2 border-ink bg-panel"
    >
      <span
        className="absolute inset-0 border-t-2 border-water bg-water-fill transition-transform duration-500"
        style={{ transform: `translateY(${(1 - level) * 100}%)` }}
      />
      <span className="tabular relative flex h-full items-center justify-center text-3xl font-bold">{formatPercent(level)}</span>
    </div>
  );
}
