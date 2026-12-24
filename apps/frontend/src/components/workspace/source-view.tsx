"use client";

import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import type { ModelDetail } from "@/lib/api";
import { useCreateModel, useUpdateModel } from "@/lib/queries";
import { DocumentEditor, useValidation } from "../editor/document-editor";
import { Button } from "../ui/button";
import { Notice } from "../ui/feedback";

/** Source of a stored model. Examples are read-only on the server, so edits become a new model. */
export function SourceView({
  model,
  draft,
  dirty,
  onDraft,
  onSaved,
}: {
  model: ModelDetail;
  draft: string;
  dirty: boolean;
  onDraft: (source: string) => void;
  onSaved: (sent: string, saved: string) => void;
}) {
  const router = useRouter();
  const update = useUpdateModel(model.id);
  const create = useCreateModel();
  const [revision, setRevision] = useState(0);
  const document = useMemo(() => ({ source: draft, format: model.format }), [draft, model.format]);
  const validation = useValidation(document);
  const saving = update.isPending || create.isPending;
  const ready = dirty && !saving && validation.current && validation.report?.valid === true;
  const failure = update.error ?? create.error;

  const save = () => {
    if (!ready) return;
    if (model.builtin) {
      create.mutate(document, { onSuccess: (copy) => router.push(`/models/${encodeURIComponent(copy.id)}`) });
    } else {
      update.mutate(document, { onSuccess: (saved) => onSaved(document.source, saved.source) });
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-panel max-lg:h-[75dvh]">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2 text-sm">
        <p className="mr-auto text-muted">
          {model.builtin
            ? "This is an example. Your changes are saved as a model of your own."
            : dirty
              ? "Unsaved changes"
              : "All changes saved"}
        </p>
        <Button
          size="sm"
          disabled={!dirty || saving}
          onClick={() => {
            onDraft(model.source);
            setRevision((value) => value + 1);
          }}
        >
          Discard changes
        </Button>
        <Button size="sm" variant="primary" disabled={!ready} onClick={save}>
          {saving ? "Saving" : model.builtin ? "Save as my model" : "Save"}
        </Button>
      </div>
      {failure && <Notice tone="bad" className="m-3">The model was not saved. {failure.message}</Notice>}
      <DocumentEditor
        key={revision}
        document={document}
        validation={validation}
        onChange={onDraft}
        onSave={save}
        className="flex-1"
      />
    </div>
  );
}
