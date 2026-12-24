"use client";

import { useMutation } from "@tanstack/react-query";
import { FileUp } from "lucide-react";
import dynamic from "next/dynamic";
import { useState } from "react";
import { api, type ImportedModel } from "@/lib/api";
import { plural } from "@/lib/format";
import { useDebounced } from "@/lib/hooks";
import { Button } from "../ui/button";
import { ConfirmDialog } from "../ui/confirm-dialog";
import { ErrorNotice, Notice } from "../ui/feedback";
import { Field } from "../ui/field";
import { Segmented } from "../ui/segmented";
import { SaveableDocument } from "./new-model";

const Formula = dynamic(() => import("../ui/formula").then((module) => module.Formula), { ssr: false });

type Converted = ImportedModel & { origin: string };
type Mode = "vensim" | "latex";

export function ImportModel() {
  const [converted, setConverted] = useState<Converted | null>(null);
  const [mode, setMode] = useState<Mode>("vensim");
  const [text, setText] = useState("");
  const [original, setOriginal] = useState("");
  const [asking, setAsking] = useState(false);
  const accept = (result: Converted) => {
    setConverted(result);
    setOriginal(result.source);
  };
  if (!converted) {
    return (
      <div className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-6 sm:px-6 sm:py-10">
        <h1>Import a model</h1>
        <Segmented
          label="Import from"
          value={mode}
          onChange={setMode}
          options={[
            { value: "vensim", label: "Vensim file" },
            { value: "latex", label: "LaTeX equations" },
          ]}
        />
        {mode === "vensim" ? (
          <Upload onConverted={accept} />
        ) : (
          <LatexForm text={text} onText={setText} onConverted={accept} />
        )}
      </div>
    );
  }
  const edited = converted.source !== original;
  const restart = () => {
    setAsking(false);
    setConverted(null);
  };
  return (
    <SaveableDocument
      title={`Imported ${converted.origin}`}
      document={converted}
      edited={edited}
      onChange={(source) => setConverted((current) => current && { ...current, source })}
      controls={<Button onClick={() => (edited ? setAsking(true) : restart())}>Start again</Button>}
    >
      {asking && (
        <ConfirmDialog
          title="Start again?"
          body="Your changes to the imported model are lost."
          action="Start again"
          keep="Keep editing"
          busy={false}
          onConfirm={restart}
          onClose={() => setAsking(false)}
        />
      )}
      {converted.warnings.length > 0 ? (
        <Notice tone="warn">
          <details open>
            <summary className="font-semibold">
              {plural(converted.warnings.length, "part")} could not be converted exactly
            </summary>
            <ul className="mt-1 max-h-40 list-disc overflow-auto pl-5">
              {converted.warnings.map((warning, index) => (
                <li key={index}>{warning}</li>
              ))}
            </ul>
          </details>
        </Notice>
      ) : (
        <Notice tone="info">Everything was converted. Review the model, then create it.</Notice>
      )}
    </SaveableDocument>
  );
}

function Upload({ onConverted }: { onConverted: (result: Converted) => void }) {
  const [over, setOver] = useState(false);
  const convert = useMutation({
    mutationFn: async (file: File) => ({ ...(await api.importVensim(file)), origin: file.name }),
    onSuccess: onConverted,
  });
  const accept = (file: File | undefined) => {
    if (file) convert.mutate(file);
  };
  return (
    <>
      <p className="text-muted">
        The equations of an .mdl file are converted to YAML. You can review and edit the result before anything is saved.
      </p>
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
        className={`flex min-h-56 flex-col items-center justify-center gap-3 rounded-lg border-2 border-dashed p-6 text-center has-focus-visible:outline-2 has-focus-visible:outline-dye ${over ? "border-water bg-water-fill" : "border-line-strong bg-panel"}`}
      >
        <FileUp aria-hidden className="size-7 text-water" />
        <span className="font-semibold">{convert.isPending ? "Converting the file" : "Drop an .mdl file here, or choose one"}</span>
        <input
          type="file"
          accept=".mdl"
          disabled={convert.isPending}
          onChange={(event) => {
            accept(event.target.files?.[0]);
            event.target.value = "";
          }}
          className="sr-only"
        />
      </label>
      {convert.isError && <Notice tone="bad">The file was not converted. {convert.error.message}</Notice>}
    </>
  );
}

const EXAMPLE = String.raw`\frac{dS}{dt} = -\beta S I
\frac{dI}{dt} = \beta S I - \gamma I
\frac{dR}{dt} = \gamma I
\beta = 0.0005
\gamma = 0.1
S(0) = 990
I(0) = 10
R(0) = 0`;

function LatexForm({
  text,
  onText,
  onConverted,
}: {
  text: string;
  onText: (text: string) => void;
  onConverted: (result: Converted) => void;
}) {
  const convert = useMutation({
    mutationFn: async () => ({ ...(await api.importLatex(text)), origin: "equations" }),
    onSuccess: onConverted,
  });
  const preview = useDebounced(text, 250);
  const lines = preview.split(/\\\\|\n/).map((line) => line.trim()).filter(Boolean);
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(event) => {
        event.preventDefault();
        convert.mutate();
      }}
    >
      <p className="text-muted">
        Write one equation on each line: rates of change as <code className="font-mono">{"\\frac{dS}{dt}"}</code>, starting values
        as <code className="font-mono">S(0)</code>, and constants with a number.
      </p>
      <Field label="Equations">
        <textarea
          rows={10}
          spellCheck={false}
          autoCapitalize="off"
          value={text}
          placeholder={EXAMPLE}
          onChange={(event) => onText(event.target.value)}
          className="w-full rounded-md border border-line-strong bg-panel px-3 py-2 font-mono text-[0.8125rem] leading-relaxed placeholder:text-muted"
        />
      </Field>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={text.trim() === "" || convert.isPending}>
          {convert.isPending ? "Converting" : "Convert"}
        </Button>
        <Button onClick={() => onText(EXAMPLE)}>Use the example</Button>
      </div>
      {convert.isError && <ErrorNotice title="The equations were not converted" error={convert.error} />}
      {lines.length > 0 && (
        <section aria-label="Preview" className="rounded-lg border border-line bg-panel p-4">
          <h2 className="text-[0.9375rem]">Preview</h2>
          <div className="mt-2 flex flex-col gap-1">
            {lines.map((line, index) => (
              <Formula key={index} latex={line.replace(/^\$+|\$+$/g, "")} display />
            ))}
          </div>
        </section>
      )}
    </form>
  );
}
