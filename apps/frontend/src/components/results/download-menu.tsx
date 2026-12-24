"use client";

import { useMutation } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { api, urls, type DocumentFormat, type Run } from "@/lib/api";
import { saveFile } from "@/lib/download";
import { useThemeName } from "@/lib/hooks";
import { useDocumentFormats } from "@/lib/queries";
import { ErrorNotice } from "../ui/feedback";
import { Menu, menuItemClass } from "../ui/menu";

const DATA = [
  { format: "csv", label: "Data as CSV" },
  { format: "parquet", label: "Data as Parquet" },
  { format: "json", label: "Data as JSON" },
] as const;
const DOCUMENTS: Record<DocumentFormat, string> = { pdf: "Report as PDF", docx: "Report as Word file" };

/** Reports that take the server some seconds. Failures are shown by `DocumentError` below the header. */
export function useDocument(run: Run) {
  return useMutation({
    mutationFn: async (format: DocumentFormat) =>
      saveFile(await api.getDocument(run.id, format), `${run.model_title.replace(/[^\p{L}\p{N}]+/gu, "-")}.${format}`),
  });
}

export function DownloadMenu({ runId, work }: { runId: string; work: ReturnType<typeof useDocument> }) {
  const theme = useThemeName();
  const formats = useDocumentFormats().data ?? [];
  return (
    <Menu label={work.isPending ? "Writing the report" : "Download"} icon={<Download aria-hidden className="size-4" />}>
      <a className={menuItemClass} href={urls.report(runId, theme)} target="_blank" rel="noreferrer">
        Open report
      </a>
      <a className={menuItemClass} href={urls.report(runId, theme)} download>
        Report as HTML
      </a>
      {formats.map((format) => (
        <button key={format} type="button" className={menuItemClass} disabled={work.isPending} onClick={() => work.mutate(format)}>
          {DOCUMENTS[format]}
        </button>
      ))}
      {DATA.map(({ format, label }) => (
        <a key={format} className={menuItemClass} href={urls.export(runId, format)} download>
          {label}
        </a>
      ))}
    </Menu>
  );
}

export function DocumentError({ work }: { work: ReturnType<typeof useDocument> }) {
  if (!work.isError) return null;
  return <ErrorNotice title={`${DOCUMENTS[work.variables]} did not work`} error={work.error} className="m-3" />;
}
