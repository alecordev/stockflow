"use client";

import { Download, Pencil } from "lucide-react";
import dynamic from "next/dynamic";
import { useEffect } from "react";
import { ApiError, urls, type Story } from "@/lib/api";
import { useThemeName } from "@/lib/hooks";
import { useStory } from "@/lib/queries";
import { ButtonLink, buttonClass } from "../ui/button";
import { LoadError, Loading } from "../ui/feedback";
import { BlockView, TEXT_WIDTH } from "./blocks";

const StoryEditor = dynamic(() => import("./story-editor").then((module) => module.StoryEditor), {
  ssr: false,
  loading: () => <Loading what="editor" className="flex-1" />,
});

export function StoryPage({ id, edit = false }: { id: string; edit?: boolean }) {
  const story = useStory(id);
  if (story.isPending) return <Loading what="story" className="flex-1" />;
  if (!story.data) {
    const missing = story.error instanceof ApiError && story.error.status === 404;
    return (
      <div className="flex flex-col items-start gap-4 p-6">
        {missing ? (
          <>
            <h1>This story does not exist</h1>
            <ButtonLink href="/stories">Open the list of stories</ButtonLink>
          </>
        ) : (
          <LoadError what="the story" error={story.error} onRetry={() => void story.refetch()} />
        )}
      </div>
    );
  }
  return edit ? <StoryEditor story={story.data} /> : <Reading story={story.data} />;
}

const written = new Intl.DateTimeFormat("en", { day: "numeric", month: "long", year: "numeric" });

function Reading({ story }: { story: Story }) {
  const theme = useThemeName();
  useEffect(() => {
    document.title = `${story.title}, Stockflow`;
  }, [story.title]);
  const id = encodeURIComponent(story.id);
  return (
    <div className="flex-1 bg-panel">
      <div className="mx-auto flex max-w-5xl flex-wrap justify-end gap-2 px-4 pt-4 sm:px-6">
        <a className={buttonClass("quiet", "sm")} href={urls.story(story.id, theme)} download title="One file that works without this server">
          <Download aria-hidden className="size-4" /> Download as a web page
        </a>
        <ButtonLink variant="quiet" size="sm" href={`/stories/${id}/edit`}>
          <Pencil aria-hidden className="size-4" /> Edit
        </ButtonLink>
      </div>
      <article className="mx-auto flex max-w-5xl flex-col gap-9 px-4 pt-6 pb-20 sm:px-6 sm:pt-10">
        <StoryHeading title={story.title} description={story.description} note={`Last changed on ${written.format(new Date(story.updated_at))}`} />
        {story.blocks.length === 0 && (
          <p className={`mx-auto text-muted ${TEXT_WIDTH}`}>This story is still empty. Press Edit to add text and results.</p>
        )}
        {story.blocks.map((block, index) => (
          <BlockView key={index} block={block} run={block.kind === "text" ? undefined : story.runs[block.run_id]} />
        ))}
      </article>
    </div>
  );
}

export function StoryHeading({ title, description, note }: { title: string; description: string; note?: string }) {
  return (
    <header className={`mx-auto ${TEXT_WIDTH}`}>
      <h1 className="text-[clamp(1.875rem,1.4rem+2vw,2.75rem)] leading-[1.12]">{title}</h1>
      {description && <p className="mt-4 text-xl leading-normal text-muted">{description}</p>}
      {note && <p className="mt-4 text-sm text-muted">{note}</p>}
    </header>
  );
}
