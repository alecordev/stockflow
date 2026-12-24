"use client";

import { useMutation } from "@tanstack/react-query";
import { FileSpreadsheet } from "lucide-react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { api, type DataImport, type DataPreview, type ModelDetail } from "@/lib/api";
import { plural } from "@/lib/format";
import { buildImport, startForm, type ImportForm } from "@/lib/measurements";
import { useCreateModel, useUpdateModel } from "@/lib/queries";
import { calibrateHref } from "@/lib/run-settings";
import { Button, ButtonLink } from "../ui/button";
import { ErrorNotice, Loading, Notice } from "../ui/feedback";
import { Field, Select } from "../ui/field";
import { WithModel } from "../workspace/with-model";
import { MappingForm } from "./mapping-form";
import { PreviewTable } from "./preview-table";

const ImportResult = dynamic(() => import("./import-result").then((module) => module.ImportResult), {
  ssr: false,
  loading: () => <Loading what="charts" />,
});

export function DataPage({ id }: { id: string }) {
  return <WithModel id={id}>{(model) => <Import model={model} />}</WithModel>;
}

type Opened = { file: File; preview: DataPreview };

/** Measurements from a file into the model: choose, map, look at the result, save. */
function Import({ model }: { model: ModelDetail }) {
  const router = useRouter();
  const [opened, setOpened] = useState<Opened | null>(null);
  const [form, setForm] = useState<ImportForm | null>(null);
  const [result, setResult] = useState<DataImport | null>(null);
  const update = useUpdateModel(model.id);
  const create = useCreateModel();
  const saving = update.isPending || create.isPending;

  useEffect(() => {
    document.title = `Add measurements to ${model.title}, Stockflow`;
  }, [model.title]);

  const open = useMutation({
    mutationFn: async ({ file, sheet }: { file: File; sheet?: string }) => ({ file, preview: await api.previewData(file, sheet) }),
    onSuccess: (next) => {
      setOpened(next);
      setForm(startForm(next.preview, model.definition));
      setResult(null);
      convert.reset();
    },
  });
  const built = useMemo(
    () => (opened && form ? buildImport(form, opened.preview, model.definition) : null),
    [opened, form, model.definition],
  );
  const convert = useMutation({
    mutationFn: () => api.importData(opened!.file, model, built!.options!),
    onSuccess: setResult,
  });
  const change = (next: ImportForm) => {
    setForm(next);
    setResult(null);
    convert.reset();
    update.reset();
    create.reset();
  };
  const save = (then: "model" | "calibrate") => {
    if (!result) return;
    const names = result.series.map((series) => series.name);
    const onSuccess = (saved: ModelDetail) =>
      router.push(then === "calibrate" ? calibrateHref(saved.id, names) : `/models/${encodeURIComponent(saved.id)}`);
    const document = { source: result.source, format: result.format };
    if (model.builtin) create.mutate(document, { onSuccess });
    else update.mutate(document, { onSuccess });
  };

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-7 px-4 py-6 sm:px-6 sm:py-8">
      <header className="flex flex-wrap items-center gap-3">
        <div className="mr-auto min-w-0">
          <h1>Add measurements</h1>
          <p className="text-muted">To {model.title}, from a CSV or Excel file. Nothing is saved until the last step.</p>
        </div>
        <ButtonLink href={`/models/${encodeURIComponent(model.id)}`}>Back to the model</ButtonLink>
      </header>

      <section aria-labelledby="file" className="flex flex-col gap-4">
        <h2 id="file">1. File</h2>
        <FileDrop name={opened?.file.name ?? null} busy={open.isPending} onFile={(file) => open.mutate({ file })} />
        {open.isError && <ErrorNotice title="The file could not be read" error={open.error} />}
        {opened && (
          <>
            <div className="flex flex-wrap items-end gap-x-5 gap-y-2">
              {opened.preview.sheets.length > 1 && (
                <div className="w-56">
                  <Field label="Sheet">
                    <Select
                      value={opened.preview.sheet ?? ""}
                      disabled={open.isPending}
                      onChange={(event) => open.mutate({ file: opened.file, sheet: event.target.value })}
                    >
                      {opened.preview.sheets.map((sheet) => (
                        <option key={sheet} value={sheet}>
                          {sheet}
                        </option>
                      ))}
                    </Select>
                  </Field>
                </div>
              )}
              <p className="py-2 text-sm text-muted">
                {plural(opened.preview.rows, "row")}
                {opened.preview.rows > opened.preview.preview.length && `, the first ${opened.preview.preview.length} shown`}
              </p>
            </div>
            {opened.preview.warnings.map((text) => (
              <Notice key={text} tone="warn">
                {text}
              </Notice>
            ))}
            <PreviewTable preview={opened.preview} time={form?.time ?? ""} used={form?.rows.filter((row) => row.included).map((row) => row.column) ?? []} />
          </>
        )}
      </section>

      {opened && form && (
        <section aria-labelledby="mapping" className="flex flex-col gap-4">
          <h2 id="mapping">2. What the columns mean</h2>
          <MappingForm key={`${opened.file.name}:${opened.preview.sheet}`} preview={opened.preview} definition={model.definition} form={form} onChange={change} />
          {built?.problem && <p className="text-sm text-muted">{built.problem}</p>}
          {convert.isError && <ErrorNotice title="The measurements were not imported" error={convert.error} />}
          {!result && (
            <Button variant="primary" className="self-start" disabled={!built?.options || convert.isPending} onClick={() => convert.mutate()}>
              {convert.isPending ? "Reading the file" : "Show the result"}
            </Button>
          )}
        </section>
      )}

      {opened && result && (
        <section aria-labelledby="result" className="flex flex-col gap-4">
          <h2 id="result">3. Result</h2>
          <ImportResult result={result} definition={model.definition} />
          {(update.error ?? create.error) && <ErrorNotice title="The model was not saved" error={update.error ?? create.error} />}
          {model.builtin && <p className="text-sm text-muted">This is an example, so the measurements go into a copy that is yours.</p>}
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" disabled={saving} onClick={() => save("calibrate")}>
              {saving ? "Saving" : model.builtin ? "Save as my model and calibrate" : "Save and calibrate"}
            </Button>
            <Button disabled={saving} onClick={() => save("model")}>
              {model.builtin ? "Save as my model" : "Save to the model"}
            </Button>
          </div>
        </section>
      )}
    </div>
  );
}

function FileDrop({ name, busy, onFile }: { name: string | null; busy: boolean; onFile: (file: File) => void }) {
  const [over, setOver] = useState(false);
  const accept = (file: File | undefined) => {
    if (file && !busy) onFile(file);
  };
  return (
    <label
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault();
        setOver(false);
        accept(event.dataTransfer.files[0]);
      }}
      className={`flex items-center justify-center gap-3 rounded-lg border-2 border-dashed p-6 text-center has-focus-visible:outline-2 has-focus-visible:outline-dye ${name ? "" : "min-h-44 flex-col"} ${over ? "border-water bg-water-fill" : "border-line-strong bg-panel"}`}
    >
      <FileSpreadsheet aria-hidden className="size-7 shrink-0 text-water" />
      <span className="min-w-0 wrap-anywhere">
        <span className="font-semibold">{busy ? "Reading the file" : name ? name : "Drop a CSV or Excel file here, or choose one"}</span>
        <span className="block text-sm text-muted">
          {name ? "Drop or choose another file to replace it" : "One row for each time, with a header row. A column of dates or numbers tells the time."}
        </span>
      </span>
      <input
        type="file"
        accept=".csv,.tsv,.txt,.xlsx"
        disabled={busy}
        onChange={(event) => {
          accept(event.target.files?.[0]);
          event.target.value = "";
        }}
        className="sr-only"
      />
    </label>
  );
}
