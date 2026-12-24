"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BookPlus } from "lucide-react";
import { createContext, useContext, useState } from "react";
import { api, type Block, type MapSpec, type Run } from "@/lib/api";
import type { Panel } from "@/lib/panels";
import { keys, useStories } from "@/lib/queries";
import { blockForPanel, blockProblem, bodyOf, fitBlock, MAX_BLOCKS, newBlock } from "@/lib/stories";
import { Button, ButtonLink } from "../ui/button";
import { Dialog } from "../ui/dialog";
import { ErrorNotice, LoadError, Loading } from "../ui/feedback";
import { Field, Select, TextInput } from "../ui/field";

type Told = { run: Run; shown: readonly string[]; all: readonly string[] };

/** The run whose charts can go into a story. Charts elsewhere, such as a comparison, have no such button. */
const StoryContext = createContext<Told | null>(null);

export function StoryCharts({ value, children }: { value: Told | null; children: React.ReactNode }) {
  return <StoryContext value={value}>{children}</StoryContext>;
}

export function AddChart({ panel }: { panel: Panel }) {
  const told = useContext(StoryContext);
  const block = told && blockForPanel(panel, told.run.id, told.shown, told.all);
  return block && <AddIcon what={panel.title} block={block} />;
}

export function AddMap({ map, dataset }: { map: MapSpec; dataset: string }) {
  const told = useContext(StoryContext);
  return told && <AddIcon what={map.title} block={{ kind: "map", run_id: told.run.id, map: map.id, dataset, caption: "" }} />;
}

function AddIcon({ what, block }: { what: string; block: Block }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="quiet" size="icon" className="size-8" aria-label={`Add to a story: ${what}`} title="Add to a story" onClick={() => setOpen(true)}>
        <BookPlus aria-hidden className="size-4" />
      </Button>
      {open && <AddDialog title={`Add “${what}” to a story`} blocks={[block]} onClose={() => setOpen(false)} />}
    </>
  );
}

const PARTS = [
  { kind: "diagram", label: "The diagram of the model" },
  { kind: "numbers", label: "Numbers at the end of the run" },
  { kind: "sliders", label: "Sliders to try other values" },
] as const;

/** Button on the page of a run: the parts of a story that are not a chart. */
export function AddRun({ run }: { run: Run }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>
        <BookPlus aria-hidden className="size-4" /> Add to a story
      </Button>
      {open && <AddDialog title="Add this run to a story" run={run} onClose={() => setOpen(false)} />}
    </>
  );
}

function AddDialog({ title, blocks, run, onClose }: { title: string; blocks?: readonly Block[]; run?: Run; onClose: () => void }) {
  const client = useQueryClient();
  const stories = useStories();
  const [chosen, setChosen] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [part, setPart] = useState<(typeof PARTS)[number]["kind"]>("diagram");
  const target = chosen ?? stories.data?.[0]?.id ?? "";
  const add = useMutation({
    mutationFn: async () => {
      let added = blocks ?? [];
      if (run) {
        const [result, model] = await Promise.all([
          client.fetchQuery({ queryKey: keys.results(run.id), queryFn: ({ signal }) => api.getResults(run.id, signal), staleTime: Infinity }),
          // Only the order of the sliders depends on the model, so a run of a deleted one still works.
          api.getModel(run.model_id).catch(() => null),
        ]);
        added = [fitBlock(newBlock(part, run.id), result, model?.definition)];
        const problem = blockProblem(added[0]!);
        if (problem) throw new Error(problem);
      }
      if (target === "") return api.createStory({ title: name.trim(), description: "", blocks: [...added] });
      // Read again right before writing: the story may have changed since the list was loaded.
      const story = await api.getStory(target);
      if (story.blocks.length + added.length > MAX_BLOCKS) throw new Error(`This story is full: it has ${MAX_BLOCKS} blocks.`);
      return api.updateStory(target, { ...bodyOf(story), blocks: [...story.blocks, ...added] });
    },
    onSuccess: (story) => {
      client.setQueryData(keys.story(story.id), story);
      void client.invalidateQueries({ queryKey: keys.stories, exact: true });
    },
  });

  return (
    <Dialog title={title} onClose={onClose}>
      {add.data ? (
        <div className="flex flex-col gap-4">
          <p role="status">Added at the end of “{add.data.title}”.</p>
          <div className="flex flex-wrap justify-end gap-2">
            <Button onClick={onClose}>Stay here</Button>
            <ButtonLink variant="primary" href={`/stories/${encodeURIComponent(add.data.id)}/edit`}>
              Open the story
            </ButtonLink>
          </div>
        </div>
      ) : (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            add.mutate();
          }}
        >
          {run && (
            <Field label="What to add" hint="For a chart, use the button next to that chart.">
              <Select value={part} onChange={(event) => setPart(event.target.value as typeof part)}>
                {PARTS.map(({ kind, label }) => (
                  <option key={kind} value={kind}>
                    {label}
                  </option>
                ))}
              </Select>
            </Field>
          )}
          {stories.isPending && <Loading what="stories" />}
          {stories.isError && <LoadError what="the stories" error={stories.error} onRetry={() => void stories.refetch()} />}
          {stories.data && stories.data.length > 0 && (
            <Field label="Story">
              <Select value={target} onChange={(event) => setChosen(event.target.value)}>
                {stories.data.map((story) => (
                  <option key={story.id} value={story.id}>
                    {story.title}
                  </option>
                ))}
                <option value="">A new story</option>
              </Select>
            </Field>
          )}
          {stories.data && target === "" && (
            <Field label="Title of the new story">
              <TextInput required value={name} onChange={(event) => setName(event.target.value)} />
            </Field>
          )}
          {add.isError && <ErrorNotice title="Nothing was added" error={add.error} />}
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>Cancel</Button>
            <Button type="submit" variant="primary" disabled={!stories.data || add.isPending || (target === "" && name.trim() === "")}>
              {add.isPending ? "Adding" : "Add"}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}
