"use client";

import { useState, type ReactNode } from "react";
import { ApiError, type ModelDetail } from "@/lib/api";
import { useModel } from "@/lib/queries";
import { ButtonLink } from "../ui/button";
import { LoadError, Loading, Notice } from "../ui/feedback";
import { IssueList } from "../ui/issue-list";
import { LeaveGuard } from "../ui/leave-guard";
import { SourceView } from "./source-view";

/** Loads a model for a page: waiting, errors, and a text that this version of Stockflow refuses. */
export function WithModel({ id, children }: { id: string; children: (model: ModelDetail) => ReactNode }) {
  const model = useModel(id);
  if (model.isPending) return <Loading what="model" className="flex-1" />;
  if (model.isError) {
    const missing = model.error instanceof ApiError && model.error.status === 404;
    return (
      <div className="flex flex-col items-start gap-4 p-6">
        {missing ? (
          <>
            <h1>This model does not exist</h1>
            <ButtonLink href="/">Open the model library</ButtonLink>
          </>
        ) : (
          <LoadError what="the model" error={model.error} onRetry={() => void model.refetch()} />
        )}
      </div>
    );
  }
  if (model.data.problems.length > 0) return <Repair key={model.data.updated_at} model={model.data} />;
  return children(model.data);
}

/** Only the text: everything else is computed from a model that can be read. */
function Repair({ model }: { model: ModelDetail }) {
  const [draft, setDraft] = useState(model.source);
  const dirty = draft !== model.source;
  return (
    <div className="flex flex-1 flex-col lg:h-[calc(100dvh-3.5625rem)] lg:flex-none">
      <header className="border-b border-line bg-panel px-4 py-3 sm:px-6">
        <h1 className="text-xl">{model.title}</h1>
      </header>
      <LeaveGuard active={dirty} what="this model" />
      <Notice tone="warn" className="m-3">
        <p className="mb-2">This version of Stockflow cannot read the model. Correct the text and save it.</p>
        <IssueList issues={model.problems} />
      </Notice>
      <SourceView model={model} draft={draft} dirty={dirty} onDraft={setDraft} onSaved={(_, saved) => setDraft(saved)} />
    </div>
  );
}
