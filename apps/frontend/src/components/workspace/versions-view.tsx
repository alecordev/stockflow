"use client";

import { useMemo, useState } from "react";
import type { ModelDetail, VersionDetail } from "@/lib/api";
import { countChanges, diffLines, foldDiff, type DiffRow } from "@/lib/diff";
import { formatRelativeTime, plural } from "@/lib/format";
import { useNow } from "@/lib/hooks";
import { useRestoreVersion, useVersion, useVersions } from "@/lib/queries";
import { Button } from "../ui/button";
import { ConfirmDialog } from "../ui/confirm-dialog";
import { LoadError, Loading, Notice } from "../ui/feedback";
import { Field, Select } from "../ui/field";
import { Segmented } from "../ui/segmented";

/** Saved versions of a model: read one, compare it with another, or bring it back. */
export function VersionsView({
  model,
  unsaved,
  onRestored,
}: {
  model: ModelDetail;
  unsaved: boolean;
  onRestored: (model: ModelDetail) => void;
}) {
  const versions = useVersions(model.id);
  const now = useNow();
  const [chosen, setChosen] = useState<number | null>(null);
  const [against, setAgainst] = useState<number | null>(null);
  const [mode, setMode] = useState<"changes" | "text">("changes");
  const [asking, setAsking] = useState(false);
  const restore = useRestoreVersion(model.id);
  const list = versions.data ?? [];
  const newest = list[0]?.number ?? null;
  const number = chosen ?? newest;
  // A version is compared with the one before it, which answers "what did this change?".
  const other = against ?? list.find((item) => number !== null && item.number < number)?.number ?? null;
  const shown = useVersion(model.id, number);
  const base = useVersion(model.id, other);

  if (versions.isPending) return <Loading what="versions" />;
  if (versions.isError) {
    return (
      <div className="p-6">
        <LoadError what="the versions" error={versions.error} onRetry={() => void versions.refetch()} />
      </div>
    );
  }
  if (list.length === 0) {
    return (
      <p className="max-w-[60ch] p-6 text-muted">
        {model.builtin
          ? "This is an example, which never changes. Duplicate it to get a model with a history."
          : "There are no saved versions yet. Each saved change adds one."}
      </p>
    );
  }
  return (
    <div className="grid min-h-0 flex-1 md:grid-cols-[15rem_minmax(0,1fr)] md:grid-rows-[minmax(0,1fr)]">
      <ol aria-label="Versions" className="min-h-0 overflow-y-auto border-line bg-panel p-2 max-md:max-h-52 max-md:border-b md:border-r">
        {list.map((version) => (
          <li key={version.number}>
            <button
              type="button"
              aria-pressed={version.number === number}
              onClick={() => {
                setChosen(version.number);
                setAgainst(null);
              }}
              className={`w-full rounded-md px-3 py-2 text-left text-sm ${version.number === number ? "bg-ink text-panel" : "hover:bg-ink/8"}`}
            >
              <span className="block font-semibold">
                Version {version.number}
                {version.number === newest && ", current"}
              </span>
              <span className={version.number === number ? "" : "text-muted"}>{formatRelativeTime(version.created_at, now)}</span>
            </button>
          </li>
        ))}
      </ol>
      <div className="flex min-h-0 min-w-0 flex-col bg-panel">
        <div className="flex flex-wrap items-end gap-3 border-b border-line px-4 py-2.5">
          <Segmented
            label="Show"
            value={mode}
            onChange={setMode}
            options={[
              { value: "changes", label: "Changes" },
              { value: "text", label: "Text" },
            ]}
          />
          {mode === "changes" && list.length > 1 && (
            <Field label="Compared with">
              <Select value={other ?? ""} onChange={(event) => setAgainst(Number(event.target.value))}>
                {other === null && <option value="">Choose a version</option>}
                {list
                  .filter((version) => version.number !== number)
                  .map((version) => (
                    <option key={version.number} value={version.number}>
                      Version {version.number}
                    </option>
                  ))}
              </Select>
            </Field>
          )}
          {number !== newest && !model.builtin && (
            <Button size="sm" className="ml-auto" onClick={() => setAsking(true)}>
              Restore version {number}
            </Button>
          )}
        </div>
        <div className="relative min-h-0 flex-1 overflow-auto max-md:max-h-[70dvh]">
          {(shown.isPending || (mode === "changes" && other !== null && base.isPending)) && <Loading what="version" />}
          {shown.isError && (
            <div className="p-4">
              <LoadError what="this version" error={shown.error} onRetry={() => void shown.refetch()} />
            </div>
          )}
          {shown.data && mode === "text" && (
            <pre tabIndex={0} aria-label={`Text of version ${number}`} className="p-4 font-mono text-[0.8125rem] leading-relaxed">
              {shown.data.source}
            </pre>
          )}
          {shown.data && mode === "changes" && other === null && <p className="p-4 text-muted">This is the first version.</p>}
          {shown.data && base.data && mode === "changes" && <Diff before={base.data} after={shown.data} />}
        </div>
      </div>
      {asking && (
        <ConfirmDialog
          title={`Restore version ${number}?`}
          body={`Its text becomes the current one, saved as a new version. Nothing is lost.${unsaved ? " Your unsaved text in the source view is discarded." : ""}`}
          action="Restore"
          keep="Cancel"
          busy={restore.isPending}
          error={restore.error?.message}
          onConfirm={() =>
            restore.mutate(number!, {
              onSuccess: (restored) => {
                setAsking(false);
                setChosen(null);
                setAgainst(null);
                onRestored(restored);
              },
            })
          }
          onClose={() => {
            restore.reset();
            setAsking(false);
          }}
        />
      )}
    </div>
  );
}

function Diff({ before, after }: { before: VersionDetail; after: VersionDetail }) {
  const rows = useMemo(() => diffLines(before.source, after.source), [before.source, after.source]);
  const blocks = useMemo(() => foldDiff(rows), [rows]);
  const { added, removed } = countChanges(rows);
  const [opened, setOpened] = useState<ReadonlySet<number>>(new Set());
  if (added + removed === 0) return <Notice tone="info" className="m-4">Both versions have the same text.</Notice>;
  return (
    <>
      <p className="px-4 py-2.5 text-sm">
        From version {before.number} to version {after.number}: <span className="font-semibold text-good">{plural(added, "line")} added</span>,{" "}
        <span className="font-semibold text-bad">{plural(removed, "line")} removed</span>
      </p>
      <table className="w-full min-w-[44rem] table-fixed border-t border-line font-mono text-[0.8125rem] leading-relaxed">
        <caption className="sr-only">
          Version {before.number} on the left, version {after.number} on the right
        </caption>
        <colgroup>
          <col className="w-12" />
          <col />
          <col className="w-12" />
          <col />
        </colgroup>
        {blocks.map((block, index) => (
          <tbody key={index}>
            {block.kind === "gap" && !opened.has(index) ? (
              <tr>
                <td colSpan={4} className="border-y border-line bg-sunken p-0">
                  <button
                    type="button"
                    className="w-full px-4 py-1.5 text-left font-sans text-sm text-muted hover:text-ink"
                    onClick={() => setOpened(new Set([...opened, index]))}
                  >
                    Show {plural(block.rows.length, "unchanged line")}
                  </button>
                </td>
              </tr>
            ) : (
              block.rows.map((row, at) => <DiffLine key={at} row={row} />)
            )}
          </tbody>
        ))}
      </table>
    </>
  );
}

function DiffLine({ row }: { row: DiffRow }) {
  const side = (part: DiffRow["left"], sign: "−" | "+", tone: string) => {
    const color = !row.changed ? "" : part ? tone : "bg-sunken";
    return (
      <>
        <td className={`px-2 text-right align-top text-muted select-none ${color}`}>{part?.number}</td>
        <td className={`px-2 align-top whitespace-pre-wrap wrap-anywhere ${color}`}>
          {row.changed && part && (
            <span className="mr-1.5 font-bold">
              {sign}
              <span className="sr-only">{sign === "+" ? "added: " : "removed: "}</span>
            </span>
          )}
          {part?.text}
        </td>
      </>
    );
  };
  return (
    <tr>
      {side(row.left, "−", "bg-bad/14")}
      {side(row.right, "+", "bg-good/14")}
    </tr>
  );
}
