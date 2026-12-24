"use client";

import { useMutation } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { api, type ModelDetail, type ModelExport } from "@/lib/api";
import { saveFile } from "@/lib/download";
import { ErrorNotice } from "../ui/feedback";
import { Menu, menuItemClass } from "../ui/menu";

const TARGETS: { target: ModelExport; label: string; extension: string }[] = [
  { target: "html", label: "Web page with sliders", extension: "html" },
  { target: "latex", label: "Equations as LaTeX", extension: "tex" },
  { target: "python", label: "Python program", extension: "py" },
  { target: "julia", label: "Julia program", extension: "jl" },
  { target: "matlab", label: "MATLAB program", extension: "m" },
  { target: "r", label: "R program", extension: "R" },
  { target: "javascript", label: "JavaScript", extension: "js" },
];

/** Downloads of a model in other languages. Failures are shown by `ExportError` below the header. */
export function useExport(model: ModelDetail) {
  return useMutation({
    mutationFn: async ({ target, extension }: (typeof TARGETS)[number]) =>
      saveFile(await api.exportModel(model.id, target), `${model.name}.${extension}`),
  });
}

export function ExportMenu({ model, work }: { model: ModelDetail; work: ReturnType<typeof useExport> }) {
  return (
    <Menu label="Export" icon={<Download aria-hidden className="size-4" />}>
      <button
        type="button"
        className={menuItemClass}
        onClick={() => saveFile(new Blob([model.source], { type: "text/plain" }), `${model.name}.${model.format}`)}
      >
        Model file ({model.format.toUpperCase()})
      </button>
      {TARGETS.map((item) => (
        <button key={item.target} type="button" className={menuItemClass} disabled={work.isPending} onClick={() => work.mutate(item)}>
          {item.label}
        </button>
      ))}
    </Menu>
  );
}

export function ExportError({ work }: { work: ReturnType<typeof useExport> }) {
  if (!work.isError) return null;
  return <ErrorNotice title={`The export as ${work.variables.label} did not work`} error={work.error} className="m-3" />;
}
