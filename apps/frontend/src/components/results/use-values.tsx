"use client";

import { useRouter } from "next/navigation";
import type { Run, TimeOverrides } from "@/lib/api";
import { useCreateRun } from "@/lib/queries";
import { presetHref } from "@/lib/run-settings";
import { Button, ButtonLink } from "../ui/button";
import { Notice } from "../ui/feedback";

/** Takes constants that an analysis found back into the model: as a run, or into its sliders. */
export function UseValues({ run, values, name }: { run: Run; values: Record<string, number>; name: string }) {
  const router = useRouter();
  const create = useCreateRun();
  // The values were found under the run's own settings, so they are tried under the same ones.
  const overrides = { ...(run.request.overrides as Record<string, number> | null | undefined), ...values };
  const time = run.request.time as TimeOverrides | null | undefined;
  const start = () =>
    create.mutate(
      { model_id: run.model_id, kind: "simulate", name, overrides, ...(time ? { time } : {}) },
      { onSuccess: (created) => router.push(`/runs/${encodeURIComponent(created.id)}`) },
    );
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="primary" disabled={create.isPending} onClick={start}>
        {create.isPending ? "Starting" : "Run with these values"}
      </Button>
      <ButtonLink size="sm" href={presetHref(run.model_id, overrides)}>
        Open in the model
      </ButtonLink>
      {create.isError && <Notice tone="bad" className="w-full">The run was not started. {create.error.message}</Notice>}
    </div>
  );
}
