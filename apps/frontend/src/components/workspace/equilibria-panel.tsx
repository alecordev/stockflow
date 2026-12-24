"use client";

import { useState } from "react";
import type { Equilibrium } from "@/lib/api";
import { describeStability } from "@/lib/equilibrium";
import { formatNumber, plural } from "@/lib/format";
import { humanize } from "@/lib/names";
import { useEquilibria, useGraph } from "@/lib/queries";
import { Button } from "../ui/button";
import { ErrorNotice, Loading, Notice } from "../ui/feedback";
import { Formula } from "../ui/formula";

/** Points where all stocks stand still. Searched on demand, because it can take a while. */
export function EquilibriaPanel({
  modelId,
  timeUnit,
  overrides,
}: {
  modelId: string;
  timeUnit: string;
  overrides: Record<string, number>;
}) {
  const [asked, setAsked] = useState<Record<string, number> | null>(null);
  const answer = useEquilibria(modelId, asked ?? {}, asked !== null);
  const changed = Object.keys(overrides).length;
  const outdated = asked !== null && JSON.stringify(asked) !== JSON.stringify(overrides);
  return (
    <section aria-labelledby="balance" className="flex flex-col items-start gap-3">
      <h2 id="balance">Points of balance</h2>
      <p className="max-w-[75ch] text-sm text-muted">
        States in which every stock stands still, and what happens after a small push.
        {changed > 0 && ` Uses your ${plural(changed, "changed constant")}.`}
      </p>
      {(asked === null || outdated) && <Button onClick={() => setAsked(overrides)}>{outdated ? "Search again with the new values" : "Find them"}</Button>}
      {answer.isFetching && <Loading what="points of balance" />}
      {answer.isError && <ErrorNotice title="There is no answer for this model" error={answer.error} />}
      {answer.data && !answer.isFetching && (
        <>
          {answer.data.message && <Notice tone="info">{answer.data.message}</Notice>}
          {answer.data.points.length === 0 && !answer.data.message && <p>No point of balance was found.</p>}
          <ul className="grid w-full gap-4 md:grid-cols-2">
            {answer.data.points.map((point, index) => (
              <PointCard key={index} point={point} modelId={modelId} timeUnit={timeUnit} number={index + 1} />
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

const TONES = { stable: "text-good", unstable: "text-bad", saddle: "text-warn", neutral: "text-water" } as const;

function PointCard({
  point,
  modelId,
  timeUnit,
  number,
}: {
  point: Equilibrium;
  modelId: string;
  timeUnit: string;
  number: number;
}) {
  const graph = useGraph(modelId);
  const node = (id: string) => graph.data?.nodes.find((item) => item.id === id);
  const { title, text } = describeStability(point, timeUnit);
  return (
    <li className="flex min-w-0 flex-col gap-3 rounded-lg border border-line bg-panel p-4">
      <div>
        <h3 className={TONES[point.stability]}>
          {number}. {title}
        </h3>
        <p className="mt-1 text-sm">{text}</p>
      </div>
      <dl className="flex flex-col gap-1.5 text-sm">
        {Object.entries(point.values).map(([id, value]) => (
          <div key={id} className="flex flex-wrap items-baseline gap-x-3">
            <dt className="text-muted">{node(id)?.label ?? humanize(id)}</dt>
            <dd className="tabular ml-auto font-semibold">
              {formatNumber(value)} {node(id)?.unit && <span className="font-normal text-muted">{node(id)?.unit}</span>}
            </dd>
            {point.exact?.[id] && (
              <dd className="w-full overflow-x-auto overflow-y-hidden py-1">
                <Formula latex={`= ${point.exact[id]}`} />
              </dd>
            )}
          </div>
        ))}
      </dl>
      {point.eigenvalues.length > 0 && (
        <details className="text-sm">
          <summary className="text-muted">Eigenvalues</summary>
          <ul className="tabular mt-1 font-mono text-[0.8125rem]">
            {point.eigenvalues.map(({ real, imaginary }, index) => (
              <li key={index}>
                {formatNumber(real)}
                {imaginary !== 0 && ` ${imaginary < 0 ? "−" : "+"} ${formatNumber(Math.abs(imaginary))}i`}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}
