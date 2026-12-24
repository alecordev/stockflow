"use client";

import { FileInput, Plus } from "lucide-react";
import { useDeferredValue, useMemo, useState } from "react";
import type { ModelSummary } from "@/lib/api";
import { useDeleteModel, useModels } from "@/lib/queries";
import { ButtonLink } from "../ui/button";
import { ConfirmDialog } from "../ui/confirm-dialog";
import { Empty, LoadError, Loading } from "../ui/feedback";
import { SearchInput } from "../ui/field";
import { ModelCard } from "./model-card";

function matches(model: ModelSummary, text: string, tag: string | null): boolean {
  if (tag && !model.tags.includes(tag)) return false;
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  const haystack = `${model.title} ${model.name} ${model.description} ${model.tags.join(" ")}`.toLowerCase();
  return words.every((word) => haystack.includes(word));
}

export function Library() {
  const models = useModels();
  const [text, setText] = useState("");
  const [tag, setTag] = useState<string | null>(null);
  const [doomed, setDoomed] = useState<ModelSummary | null>(null);
  const remove = useDeleteModel();
  const query = useDeferredValue(text);

  const tags = useMemo(
    () => [...new Set(models.data?.flatMap((model) => model.tags) ?? [])].sort(),
    [models.data],
  );
  const found = useMemo(() => {
    const list = (models.data ?? []).filter((model) => matches(model, query, tag));
    return { own: list.filter((model) => !model.builtin), bundled: list.filter((model) => model.builtin) };
  }, [models.data, query, tag]);
  const nothing = models.isSuccess && found.own.length + found.bundled.length === 0;

  return (
    <div className="mx-auto w-full max-w-[1500px] px-4 py-6 sm:px-6 sm:py-8">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto max-sm:w-full">Models</h1>
        <ButtonLink href="/models/import">
          <FileInput aria-hidden className="size-4" /> Import
        </ButtonLink>
        <ButtonLink href="/models/new" variant="primary">
          <Plus aria-hidden className="size-4" /> New model
        </ButtonLink>
      </header>

      <div className="mt-5 flex flex-col gap-3">
        <SearchInput onSearch={setText} aria-label="Search models" placeholder="Search by name, topic or description" className="max-w-md" />
        {tags.length > 0 && (
          <div role="group" aria-label="Filter by tag" className="flex gap-1.5 max-sm:-mx-4 max-sm:overflow-x-auto max-sm:px-4 max-sm:py-1 sm:flex-wrap">
            {tags.map((name) => (
              <button
                key={name}
                type="button"
                aria-pressed={tag === name}
                onClick={() => setTag(tag === name ? null : name)}
                className={`h-8 shrink-0 rounded-full border px-3 text-sm ${tag === name ? "border-ink bg-ink font-semibold text-panel" : "border-line-strong text-muted hover:text-ink"}`}
              >
                {name}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="mt-7 flex flex-col gap-9">
        {models.isPending && <Loading what="models" />}
        {models.isError && <LoadError what="the models" error={models.error} onRetry={() => void models.refetch()} />}
        {nothing && (
          <Empty title={models.data.length === 0 ? "No models yet" : "No model matches"}>
            <p className="text-muted">
              {models.data.length === 0
                ? "Create one from a short template, or import a Vensim file."
                : "Try another word, or clear the selected tag."}
            </p>
          </Empty>
        )}
        <ModelSection title="Your models" models={found.own} onDelete={setDoomed} />
        <ModelSection title="Examples" models={found.bundled} onDelete={setDoomed} />
      </div>

      {doomed && (
        <ConfirmDialog
          title={`Delete ${doomed.title}?`}
          body="The model and all of its runs are removed. This cannot be undone."
          action="Delete model"
          busy={remove.isPending}
          error={remove.error?.message}
          onConfirm={() => remove.mutate(doomed.id, { onSuccess: () => setDoomed(null) })}
          onClose={() => {
            remove.reset();
            setDoomed(null);
          }}
        />
      )}
    </div>
  );
}

function ModelSection({
  title,
  models,
  onDelete,
}: {
  title: string;
  models: readonly ModelSummary[];
  onDelete: (model: ModelSummary) => void;
}) {
  if (models.length === 0) return null;
  return (
    <section aria-label={title}>
      <h2 className="mb-3">{title}</h2>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,21rem),1fr))] gap-x-5 gap-y-7">
        {models.map((model) => (
          <ModelCard key={model.id} model={model} onDelete={() => onDelete(model)} />
        ))}
      </ul>
    </section>
  );
}
