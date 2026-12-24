"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { CircleCheck } from "lucide-react";
import dynamic from "next/dynamic";
import { useRef } from "react";
import { api, errorMessage, type SourceDocument } from "@/lib/api";
import { plural } from "@/lib/format";
import { useDebounced } from "@/lib/hooks";
import { Loading, Notice } from "../ui/feedback";
import { IssueList } from "../ui/issue-list";
import type { SourceEditorHandle } from "./source-editor";

const SourceEditor = dynamic(() => import("./source-editor").then((module) => module.SourceEditor), {
  ssr: false,
  loading: () => <Loading what="editor" />,
});

const NONE: never[] = [];

export function useValidation(document: SourceDocument) {
  const settled = useDebounced(document, 450);
  const query = useQuery({
    queryKey: ["validation", settled.format, settled.source],
    queryFn: ({ signal }) => api.validateModel(settled, signal),
    enabled: settled.source.trim() !== "",
    placeholderData: keepPreviousData,
    gcTime: 30_000,
  });
  const current = settled === document && !query.isFetching;
  return { report: query.data, error: query.error, current };
}

/** Source editor with the live validation result below it. */
export function DocumentEditor({
  document,
  validation,
  onChange,
  onSave,
  className = "",
}: {
  document: SourceDocument;
  validation: ReturnType<typeof useValidation>;
  onChange: (source: string) => void;
  onSave?: () => void;
  className?: string;
}) {
  const editor = useRef<SourceEditorHandle>(null);
  const { report, error, current } = validation;
  const errors = report?.errors ?? NONE;
  const warnings = report?.warnings ?? NONE;
  return (
    <div className={`flex min-h-0 flex-col ${className}`}>
      <div className="min-h-0 flex-1">
        <SourceEditor
          ref={editor}
          initial={document.source}
          format={document.format}
          issues={errors}
          warnings={warnings}
          onChange={onChange}
          onSave={onSave}
        />
      </div>
      <div aria-live="polite" className="max-h-48 shrink-0 overflow-auto border-t border-line bg-sunken px-4 py-2.5 text-sm">
        {error ? (
          <Notice tone="bad">The model could not be checked. {errorMessage(error)}</Notice>
        ) : !report ? (
          <p className="text-muted">{document.source.trim() ? "Checking the model" : "The document is empty."}</p>
        ) : (
          <div className={`flex flex-col gap-2 ${current ? "" : "opacity-60"}`}>
            {errors.length > 0 && (
              <div>
                <p className="font-semibold text-bad">{plural(errors.length, "error")}</p>
                <IssueList issues={errors} onSelect={(issue) => editor.current?.reveal(issue)} />
              </div>
            )}
            {warnings.length > 0 && (
              <div>
                <p className="font-semibold text-warn">{plural(warnings.length, "warning")}</p>
                <IssueList issues={warnings} onSelect={(issue) => editor.current?.reveal(issue)} />
              </div>
            )}
            {report.valid && errors.length === 0 && (
              <p className="flex items-center gap-2 font-semibold text-good">
                <CircleCheck aria-hidden className="size-4" /> The model is valid
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
