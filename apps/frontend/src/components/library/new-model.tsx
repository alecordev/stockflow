"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import type { SourceDocument, SourceFormat } from "@/lib/api";
import { useCreateModel } from "@/lib/queries";
import { TEMPLATES } from "@/lib/templates";
import { DocumentEditor, useValidation } from "../editor/document-editor";
import { Button } from "../ui/button";
import { Notice } from "../ui/feedback";
import { LeaveGuard } from "../ui/leave-guard";
import { Segmented } from "../ui/segmented";

const FORMATS: { value: SourceFormat; label: string }[] = [
  { value: "yaml", label: "YAML" },
  { value: "toml", label: "TOML" },
  { value: "json", label: "JSON" },
];

export function NewModel() {
  const [document, setDocument] = useState<SourceDocument>({ format: "yaml", source: TEMPLATES.yaml });
  const untouched = document.source === TEMPLATES[document.format];
  return (
    <SaveableDocument
      key={document.format}
      title="New model"
      document={document}
      edited={!untouched}
      onChange={(source) => setDocument((current) => ({ ...current, source }))}
      controls={
        untouched ? (
          <Segmented
            label="Document format"
            options={FORMATS}
            value={document.format}
            onChange={(format) => setDocument({ format, source: TEMPLATES[format] })}
          />
        ) : (
          <span className="text-sm text-muted">{document.format.toUpperCase()} document</span>
        )
      }
    />
  );
}

/** Full-height editor for a document that is not stored yet, with a button that creates it. */
export function SaveableDocument({
  title,
  document,
  edited,
  onChange,
  controls,
  children,
}: {
  title: string;
  document: SourceDocument;
  edited: boolean;
  onChange: (source: string) => void;
  controls?: React.ReactNode;
  children?: React.ReactNode;
}) {
  const router = useRouter();
  const create = useCreateModel();
  const validation = useValidation(document);
  const ready = validation.current && validation.report?.valid === true;
  const save = () => {
    if (!ready || create.isPending) return;
    create.mutate(document, { onSuccess: (model) => router.push(`/models/${encodeURIComponent(model.id)}`) });
  };
  return (
    <div className="mx-auto flex w-full max-w-[1100px] flex-1 flex-col gap-4 px-4 py-6 sm:px-6">
      <LeaveGuard active={edited && !create.isSuccess} what="this model" />
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto">{title}</h1>
        {controls}
        <Button variant="primary" disabled={!ready || create.isPending} onClick={save}>
          {create.isPending ? "Creating model" : "Create model"}
        </Button>
      </header>
      {children}
      {create.isError && <Notice tone="bad">The model was not created. {create.error.message}</Notice>}
      <DocumentEditor
        document={document}
        validation={validation}
        onChange={onChange}
        onSave={save}
        className="h-[70dvh] flex-1 overflow-hidden rounded-lg border border-line"
      />
    </div>
  );
}
