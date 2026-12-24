"use client";

import { Copy, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import type { ModelSummary } from "@/lib/api";
import { plural } from "@/lib/format";
import { useDuplicateModel, useGraph } from "@/lib/queries";
import { Schematic } from "../diagram/schematic";
import { Button } from "../ui/button";

/** True once the element has come near the viewport. */
function useSeen<T extends Element>() {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        setSeen(true);
        observer.disconnect();
      },
      { rootMargin: "300px" },
    );
    observer.observe(ref.current!);
    return () => observer.disconnect();
  }, []);
  return [ref, seen] as const;
}

/** A model shown by its own structure: the drawing is computed from the model's graph. */
export function ModelCard({ model, onDelete }: { model: ModelSummary; onDelete: () => void }) {
  const [ref, seen] = useSeen<HTMLLIElement>();
  const graph = useGraph(model.id, seen);
  const duplicate = useDuplicateModel();
  const router = useRouter();
  const { stocks, flows } = model.counts;
  return (
    <li ref={ref} className="group relative flex flex-col">
      <div className="flex h-44 items-center justify-center overflow-hidden rounded-lg border border-line bg-panel p-3 group-hover:border-line-strong">
        {graph.data ? (
          <Schematic graph={graph.data} />
        ) : (
          <span className="text-sm text-muted">{graph.isError ? "Drawing not available" : ""}</span>
        )}
      </div>
      <div className="flex items-start gap-1 pt-2.5">
        <h3 className="min-w-0 flex-1 pt-0.5 text-base">
          <Link
            href={`/models/${encodeURIComponent(model.id)}`}
            className="after:absolute after:inset-0 after:rounded-lg group-hover:underline group-hover:underline-offset-4 focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:outline-offset-2 focus-visible:after:outline-dye"
          >
            {model.title}
          </Link>
        </h3>
        <Button
          variant="quiet"
          size="icon"
          className="relative z-10 size-8"
          aria-label={`Duplicate ${model.title}`}
          title="Duplicate"
          disabled={duplicate.isPending}
          onClick={() =>
            duplicate.mutate(model.id, { onSuccess: (copy) => router.push(`/models/${encodeURIComponent(copy.id)}`) })
          }
        >
          <Copy aria-hidden className="size-4" />
        </Button>
        {!model.builtin && (
          <Button
            variant="quiet"
            size="icon"
            className="relative z-10 size-8"
            aria-label={`Delete ${model.title}`}
            title="Delete"
            onClick={onDelete}
          >
            <Trash2 aria-hidden className="size-4" />
          </Button>
        )}
      </div>
      <p className="line-clamp-2 text-sm text-muted">{model.description}</p>
      <p className="mt-1 text-sm">
        {plural(stocks, "stock")}, {plural(flows, "flow")}
        {model.tags.length > 0 && <span className="text-muted">, tagged {model.tags.join(", ")}</span>}
      </p>
      {duplicate.isError && (
        <p role="alert" className="text-sm text-bad">
          Could not duplicate. {duplicate.error.message}
        </p>
      )}
    </li>
  );
}
