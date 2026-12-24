"use client";

import { ArrowDown, ArrowUp, ChartLine, GripVertical, Hash, Map as MapIcon, Network, Save, SlidersHorizontal, Trash2, Type, Undo2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ApiError, type Block, type Run, type Story } from "@/lib/api";
import { BLOCK_NAMES, blockProblem, bodyOf, dropPlace, entryOf, MAX_BLOCKS, moveEntry, newBlock, type BlockKind, type Entry } from "@/lib/stories";
import { useSaveStory } from "@/lib/queries";
import { Button, ButtonLink } from "../ui/button";
import { ErrorNotice } from "../ui/feedback";
import { Field, TextInput } from "../ui/field";
import { LeaveGuard } from "../ui/leave-guard";
import { Segmented } from "../ui/segmented";
import { BlockForm } from "./block-form";
import { BlockView } from "./blocks";
import { StoryHeading } from "./story-page";

const ICONS: Record<BlockKind, typeof Type> = { text: Type, chart: ChartLine, numbers: Hash, sliders: SlidersHorizontal, map: MapIcon, diagram: Network };
const KINDS = Object.keys(ICONS) as BlockKind[];
const VIEWS = [
  { value: "edit", label: "Edit" },
  { value: "preview", label: "Preview" },
] as const;

export function StoryEditor({ story }: { story: Story }) {
  const save = useSaveStory();
  const [title, setTitle] = useState(story.title);
  const [description, setDescription] = useState(story.description);
  const [entries, setEntries] = useState<readonly Entry[]>(() => story.blocks.map(entryOf));
  const [runs, setRuns] = useState<Record<string, Run>>(story.runs);
  const [saved, setSaved] = useState(() => JSON.stringify(bodyOf(story)));
  const [removed, setRemoved] = useState<{ entry: Entry; index: number } | null>(null);
  const [view, setView] = useState<"edit" | "preview">("edit");
  const [message, setMessage] = useState("");
  /** Problems are shown once somebody tried to save. */
  const [checked, setChecked] = useState(false);
  const list = useRef<HTMLOListElement>(null);

  const body = bodyOf({ title, description, blocks: entries.map((entry) => entry.block) });
  const dirty = JSON.stringify(body) !== saved;
  const problems = new Map(entries.flatMap(({ key, block }) => (blockProblem(block) ? [[key, blockProblem(block)!] as const] : [])));
  const incomplete = body.title === "" || problems.size > 0;

  useEffect(() => {
    document.title = `Edit ${story.title}, Stockflow`;
  }, [story.title]);

  const store = () => {
    setChecked(true);
    if (incomplete) {
      setView("edit");
      const first = entries.find((entry) => problems.has(entry.key));
      setMessage("The story is not saved yet: something is missing.");
      if (body.title !== "" && first) requestAnimationFrame(() => document.getElementById(first.key)?.scrollIntoView({ block: "center" }));
      return;
    }
    if (save.isPending) return;
    save.mutate(
      { id: story.id, story: body },
      {
        onSuccess: (next) => {
          setSaved(JSON.stringify(body));
          setRuns((known) => ({ ...known, ...next.runs }));
          setChecked(false);
          setMessage("Saved.");
        },
      },
    );
  };
  const latest = useRef(store);
  useEffect(() => {
    latest.current = store;
  });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "s") return;
      event.preventDefault();
      latest.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const move = (key: string, to: number) => {
    const from = entries.findIndex((entry) => entry.key === key);
    const next = moveEntry(entries, from, to);
    if (next === entries) return;
    setEntries(next);
    setMessage(`${BLOCK_NAMES[entries[from]!.block.kind]} moved to place ${to + 1} of ${entries.length}.`);
  };
  const add = (kind: BlockKind) => {
    const entry = entryOf(newBlock(kind));
    setEntries([...entries, entry]);
    setMessage(`${BLOCK_NAMES[kind]} added.`);
    requestAnimationFrame(() => {
      const card = document.getElementById(entry.key);
      card?.scrollIntoView({ block: "center" });
      card?.querySelector<HTMLElement>("textarea, input")?.focus({ preventScroll: true });
    });
  };
  const remove = (index: number) => {
    const entry = entries[index]!;
    setRemoved({ entry, index });
    setEntries(entries.filter((item) => item !== entry));
    setMessage(`${BLOCK_NAMES[entry.block.kind]} deleted.`);
    requestAnimationFrame(() => document.getElementById("undo-delete")?.focus());
  };
  const change = (key: string, update: (block: Block) => Block) =>
    setEntries((current) => current.map((entry) => (entry.key === key ? { key, block: update(entry.block) } : entry)));

  return (
    <div className="flex flex-1 flex-col">
      <header className="sticky top-0 z-30 flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line bg-panel px-4 py-3 sm:px-6">
        <h1 className="mr-auto min-w-0 truncate text-xl">{title.trim() || "Untitled story"}</h1>
        <p role="status" className="text-sm text-muted max-sm:order-last max-sm:w-full">
          {message || (dirty ? "" : "No changes")}
          {dirty && message !== "The story is not saved yet: something is missing." && <span className="ml-2">Not saved yet</span>}
        </p>
        <Segmented label="View" options={VIEWS} value={view} onChange={setView} />
        <ButtonLink href={`/stories/${encodeURIComponent(story.id)}`}>Read</ButtonLink>
        <Button variant="primary" disabled={!dirty || save.isPending} title="Ctrl+S" onClick={store}>
          <Save aria-hidden className="size-4" /> {save.isPending ? "Saving" : "Save"}
        </Button>
      </header>
      {save.isError && (
        <ErrorNotice title="The story was not saved" error={save.error} className="m-4">
          {save.error instanceof ApiError && save.error.status === 404 && <p>Somebody may have deleted the story. Copy your text before you leave.</p>}
        </ErrorNotice>
      )}
      {view === "preview" ? (
        <div className="flex-1 bg-panel">
          <div className="mx-auto flex max-w-5xl flex-col gap-9 px-4 pt-10 pb-20 sm:px-6">
            <StoryHeading title={body.title || "Untitled story"} description={description} />
            {entries.map(({ key, block }) =>
              problems.has(key) ? (
                <p key={key} className="rounded-lg border border-dashed border-line-strong p-6 text-center text-muted">
                  {BLOCK_NAMES[block.kind]}: {problems.get(key)}
                </p>
              ) : (
                <BlockView key={key} block={block} run={block.kind === "text" ? undefined : runs[block.run_id]} />
              ),
            )}
          </div>
        </div>
      ) : (
        <div className="mx-auto flex w-full max-w-4xl flex-1 flex-col gap-5 px-4 py-6 sm:px-6">
          <div className="flex flex-col gap-3 rounded-lg border border-line bg-panel p-4">
            <Field label="Title" hint={checked && body.title === "" ? "Give the story a title." : undefined}>
              <TextInput value={title} maxLength={200} aria-invalid={body.title === "" || undefined} onChange={(event) => setTitle(event.target.value)} />
            </Field>
            <Field label="Introduction" hint="One or two sentences below the title. It may stay empty.">
              <textarea
                rows={2}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                className="w-full rounded-md border border-line-strong bg-panel px-2.5 py-1.5 text-ink"
              />
            </Field>
          </div>
          {entries.length > 0 && (
            <ol ref={list} aria-label="Blocks" className="flex flex-col gap-4">
              {entries.map(({ key, block }, index) => (
                <Card
                  key={key}
                  id={key}
                  kind={block.kind}
                  index={index}
                  count={entries.length}
                  list={list}
                  problem={checked ? problems.get(key) : undefined}
                  onMove={(to) => move(key, to)}
                  onDelete={() => remove(index)}
                >
                  <BlockForm
                    block={block}
                    run={block.kind === "text" ? undefined : runs[block.run_id]}
                    onChange={(update) => change(key, update)}
                    onRun={(run) => setRuns((known) => ({ ...known, [run.id]: run }))}
                  />
                </Card>
              ))}
            </ol>
          )}
          {removed && (
            <div className="flex items-center gap-3 rounded-md border border-line bg-panel px-4 py-2 text-sm">
              <span className="mr-auto">{BLOCK_NAMES[removed.entry.block.kind]} deleted</span>
              <Button
                id="undo-delete"
                size="sm"
                onClick={() => {
                  setEntries([...entries.slice(0, removed.index), removed.entry, ...entries.slice(removed.index)]);
                  setRemoved(null);
                  setMessage(`${BLOCK_NAMES[removed.entry.block.kind]} is back.`);
                }}
              >
                <Undo2 aria-hidden className="size-4" /> Undo
              </Button>
            </div>
          )}
          <section aria-label="Add a block" className="flex flex-col gap-2">
            <h2>{entries.length === 0 ? "Start with a block" : "Add a block"}</h2>
            <div className="flex flex-wrap gap-2">
              {KINDS.map((kind) => {
                const Icon = ICONS[kind];
                return (
                  <Button key={kind} disabled={entries.length >= MAX_BLOCKS} onClick={() => add(kind)}>
                    <Icon aria-hidden className="size-4" /> {BLOCK_NAMES[kind]}
                  </Button>
                );
              })}
            </div>
            {entries.length >= MAX_BLOCKS && <p className="text-sm text-muted">A story has at most {MAX_BLOCKS} blocks.</p>}
          </section>
        </div>
      )}
      <LeaveGuard active={dirty} what="this story" />
    </div>
  );
}

function Card({
  id,
  kind,
  index,
  count,
  list,
  problem,
  onMove,
  onDelete,
  children,
}: {
  id: string;
  kind: BlockKind;
  index: number;
  count: number;
  list: React.RefObject<HTMLOListElement | null>;
  problem: string | undefined;
  onMove: (to: number) => void;
  onDelete: () => void;
  children: React.ReactNode;
}) {
  const Icon = ICONS[kind];
  const name = `${BLOCK_NAMES[kind]}, block ${index + 1} of ${count}`;
  const grip = useRef<HTMLButtonElement>(null);
  const card = useRef<HTMLLIElement>(null);
  const [target, setTarget] = useState<number | null>(null);

  /** The card follows the pointer by transform; the order changes only when it is dropped. */
  const drag = (event: React.PointerEvent) => {
    if (event.button !== 0 || !list.current || !card.current) return;
    event.preventDefault();
    grip.current?.focus();
    const element = card.current;
    const boxes = [...list.current.children].map((child) => child.getBoundingClientRect());
    const scroll = window.scrollY;
    const middles = boxes.map((box) => box.top + box.height / 2 + scroll);
    const from = event.clientY + scroll;
    const pointer = event.pointerId;
    let place = index;
    let shift = 0;
    const follow = (next: PointerEvent) => {
      if (next.pointerId !== pointer) return;
      shift = next.clientY + window.scrollY - from;
      element.style.transform = `translateY(${shift}px)`;
      // The edge that leads the way counts, so that a small card can pass a tall one without a long journey.
      place = dropPlace(middles, index, middles[index]! + shift + (Math.sign(shift) * boxes[index]!.height) / 2);
      setTarget(place);
      const edge = 90;
      if (next.clientY < edge + 60) window.scrollBy(0, -14);
      else if (next.clientY > window.innerHeight - edge) window.scrollBy(0, 14);
    };
    const finish = (keep: boolean) => {
      window.removeEventListener("pointermove", follow);
      window.removeEventListener("pointerup", drop);
      window.removeEventListener("pointercancel", cancel);
      window.removeEventListener("keydown", escape);
      element.style.transform = "";
      setTarget(null);
      if (keep) onMove(place);
    };
    const drop = () => finish(true);
    const cancel = () => finish(false);
    const escape = (key: KeyboardEvent) => key.key === "Escape" && finish(false);
    window.addEventListener("pointermove", follow);
    window.addEventListener("pointerup", drop);
    window.addEventListener("pointercancel", cancel);
    window.addEventListener("keydown", escape);
  };
  /** Moving an element in the page takes its focus away in some browsers. */
  const step = (to: number, button: HTMLElement) => {
    onMove(to);
    requestAnimationFrame(() => {
      if (document.activeElement === button) return;
      (button.matches(":disabled") ? grip.current : button)?.focus();
    });
  };
  const dragging = target !== null;
  return (
    <li
      id={id}
      ref={card}
      aria-label={name}
      className={`rounded-lg border bg-panel ${dragging ? "relative z-20 opacity-90 shadow-lg shadow-black/20" : ""} ${problem ? "border-bad" : "border-line"}`}
    >
      <div className="flex items-center gap-1 border-b border-line px-2 py-1.5">
        <button
          ref={grip}
          type="button"
          aria-label={`Move ${name}. Use the arrow keys.`}
          title="Drag, or use the arrow keys"
          className="flex size-9 cursor-grab touch-none items-center justify-center rounded-md text-muted hover:bg-ink/8 active:cursor-grabbing"
          onPointerDown={drag}
          onKeyDown={(event) => {
            const to = { ArrowUp: index - 1, ArrowDown: index + 1, Home: 0, End: count - 1 }[event.key];
            if (to === undefined) return;
            event.preventDefault();
            step(to, event.currentTarget);
          }}
        >
          <GripVertical aria-hidden className="size-4" />
        </button>
        <Icon aria-hidden className="size-4 text-muted" />
        <h3 className="mr-auto">
          {BLOCK_NAMES[kind]}
          {dragging && target !== index && <span className="ml-2 font-normal text-muted">to place {target + 1}</span>}
        </h3>
        <Button variant="quiet" size="icon" disabled={index === 0} aria-label={`Move up: ${name}`} title="Move up" onClick={(event) => step(index - 1, event.currentTarget)}>
          <ArrowUp aria-hidden className="size-4" />
        </Button>
        <Button variant="quiet" size="icon" disabled={index === count - 1} aria-label={`Move down: ${name}`} title="Move down" onClick={(event) => step(index + 1, event.currentTarget)}>
          <ArrowDown aria-hidden className="size-4" />
        </Button>
        <Button variant="quiet" size="icon" aria-label={`Delete ${name}`} title="Delete" onClick={onDelete}>
          <Trash2 aria-hidden className="size-4" />
        </Button>
      </div>
      <div className="p-4">
        {children}
        {problem && (
          <p role="alert" className="mt-3 text-sm font-semibold text-bad">
            {problem}
          </p>
        )}
      </div>
    </li>
  );
}
