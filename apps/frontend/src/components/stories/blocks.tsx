"use client";

import dynamic from "next/dynamic";
import type { Block, Run } from "@/lib/api";
import type { RunBlock } from "@/lib/stories";
import { Loading } from "../ui/feedback";
import { Markdown } from "./markdown";

const Figure = dynamic(() => import("./figures").then((module) => module.Figure), {
  ssr: false,
  loading: () => <Loading what="figure" />,
});

/** Text keeps a comfortable line length; figures may be wider. */
export const TEXT_WIDTH = "w-full max-w-[68ch]";

export function BlockView({ block, run }: { block: Block; run: Run | undefined }) {
  if (block.kind === "text") {
    return (
      <div className={`mx-auto ${TEXT_WIDTH}`}>
        <Markdown text={block.markdown} />
      </div>
    );
  }
  return (
    <figure className="flex min-w-0 flex-col gap-2.5">
      <Figure block={block} run={run} />
      <Caption block={block} />
    </figure>
  );
}

function Caption({ block }: { block: RunBlock }) {
  return block.caption && <figcaption className={`mx-auto text-center text-sm text-muted ${TEXT_WIDTH}`}>{block.caption}</figcaption>;
}
