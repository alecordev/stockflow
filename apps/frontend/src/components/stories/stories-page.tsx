"use client";

import { Pencil, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import type { StorySummary } from "@/lib/api";
import { formatRelativeTime, plural } from "@/lib/format";
import { useNow } from "@/lib/hooks";
import { useDeleteStory, useSaveStory, useStories } from "@/lib/queries";
import { Button, buttonClass } from "../ui/button";
import { ConfirmDialog } from "../ui/confirm-dialog";
import { Dialog } from "../ui/dialog";
import { Empty, ErrorNotice, LoadError, Loading } from "../ui/feedback";
import { Field, TextInput } from "../ui/field";

export function StoriesPage() {
  const stories = useStories();
  const remove = useDeleteStory();
  const now = useNow();
  const [creating, setCreating] = useState(false);
  const [doomed, setDoomed] = useState<StorySummary | null>(null);
  const begin = (
    <Button variant="primary" onClick={() => setCreating(true)}>
      <Plus aria-hidden className="size-4" /> New story
    </Button>
  );
  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5 px-4 py-6 sm:px-6 sm:py-8">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto">Stories</h1>
        {stories.data && stories.data.length > 0 && begin}
      </header>
      {stories.isPending && <Loading what="stories" />}
      {stories.isError && <LoadError what="the stories" error={stories.error} onRetry={() => void stories.refetch()} />}
      {stories.data?.length === 0 && (
        <Empty title="No stories yet">
          <p className="max-w-[60ch] text-muted">
            A story explains results to people who will never open the model: text, charts, numbers, maps and sliders in the order that you
            choose. Start one here, or press “Add to a story” on a finished run.
          </p>
          {begin}
        </Empty>
      )}
      {stories.data && stories.data.length > 0 && (
        <ul className="divide-y divide-line rounded-lg border border-line bg-panel">
          {stories.data.map((story) => (
            <li key={story.id} className="relative flex items-center gap-2 px-4 py-4 hover:bg-sunken sm:gap-3 sm:px-5">
              <div className="mr-auto min-w-0">
                <h2>
                  <Link href={`/stories/${encodeURIComponent(story.id)}`} className="after:absolute after:inset-0">
                    {story.title}
                  </Link>
                </h2>
                {story.description && <p className="line-clamp-2 max-w-[70ch] text-sm text-muted">{story.description}</p>}
                <p className="mt-1 text-sm text-muted">
                  {plural(story.blocks, "block")}, changed {formatRelativeTime(story.updated_at, now)}
                </p>
              </div>
              <Link
                href={`/stories/${encodeURIComponent(story.id)}/edit`}
                className={buttonClass("quiet", "icon", "relative z-10")}
                aria-label={`Edit ${story.title}`}
                title="Edit"
              >
                <Pencil aria-hidden className="size-4" />
              </Link>
              <Button
                variant="quiet"
                size="icon"
                className="relative z-10"
                aria-label={`Delete ${story.title}`}
                title="Delete"
                onClick={() => setDoomed(story)}
              >
                <Trash2 aria-hidden className="size-4" />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {creating && <NewStory onClose={() => setCreating(false)} />}
      {doomed && (
        <ConfirmDialog
          title="Delete this story?"
          body={`“${doomed.title}” is removed for everyone. The runs and models that it shows stay.`}
          action="Delete story"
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

function NewStory({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const save = useSaveStory();
  const [title, setTitle] = useState("");
  return (
    <Dialog title="New story" onClose={onClose}>
      <form
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate(
            { story: { title: title.trim(), description: "", blocks: [] } },
            { onSuccess: (story) => router.push(`/stories/${encodeURIComponent(story.id)}/edit`) },
          );
        }}
      >
        <Field label="Title" hint="You can change it later.">
          <TextInput autoFocus required maxLength={200} value={title} onChange={(event) => setTitle(event.target.value)} />
        </Field>
        {save.isError && <ErrorNotice title="The story was not created" error={save.error} />}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" disabled={title.trim() === "" || save.isPending}>
            {save.isPending ? "Creating" : "Create story"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
