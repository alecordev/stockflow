"use client";

import { LayoutGrid, Redo2, Undo2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type Definition, type ModelDetail } from "@/lib/api";
import { plural } from "@/lib/format";
import { record, redo, startHistory, undo, type History } from "@/lib/history";
import type { Point } from "@/lib/layout";
import {
  addRule,
  addVariable,
  arrange,
  connect,
  fixPositions,
  moveNodes,
  openLinks,
  removeRule,
  removeVariables,
  renameRule,
  renameVariable,
  setField,
  setFlowEnd,
  setRuleField,
  setTime,
  toSave,
  type End,
  type Link,
  type NewKind,
  type Outcome,
} from "@/lib/model-edit";
import { humanize } from "@/lib/names";
import { useCreateModel, useGraph, useUpdateModel } from "@/lib/queries";
import { findUses } from "@/lib/references";
import { activeName, readRules } from "@/lib/rules";
import { SECTIONS, structureOf } from "@/lib/structure";
import { useValidation } from "../editor/document-editor";
import { Button } from "../ui/button";
import { ConfirmDialog } from "../ui/confirm-dialog";
import { ErrorNotice, Notice } from "../ui/feedback";
import { IssueList } from "../ui/issue-list";
import { LeaveGuard } from "../ui/leave-guard";
import { EditorCanvas, type CanvasHandle } from "./canvas";
import { Inspector } from "./inspector";
import { Palette, TOOLS, type Tool } from "./tools";

type Doc = { definition: Definition; links: readonly Link[]; moved: boolean };
const VARIABLE_SECTIONS = new Set(Object.values(SECTIONS));

/** The node that stands for the place of a problem, if there is one. A rule is its state. */
function nodeOf(path: string): string | null {
  const [section, id] = path.split(/[.[]/);
  if (!section || !id) return null;
  return section === "rules" ? activeName(id) : VARIABLE_SECTIONS.has(section) ? id : null;
}

/** The diagram as an editor. Changes stay here until they are saved into the text of the model. */
export function ModelEditor({
  model,
  onSaved,
  onClose,
  onOpenSource,
}: {
  model: ModelDetail;
  onSaved: (model: ModelDetail) => void;
  onClose: () => void;
  onOpenSource: () => void;
}) {
  const router = useRouter();
  const known = useGraph(model.id).data;
  const [start] = useState<Doc>(() => ({ definition: fixPositions(model.definition, known), links: [], moved: false }));
  const [history, setHistory] = useState<History<Doc>>(() => startHistory(start));
  const [saved, setSaved] = useState(start);
  const [selection, setSelection] = useState<string[]>([]);
  const [tool, setTool] = useState<Tool>("select");
  const [problem, setProblem] = useState<string | null>(null);
  const [removing, setRemoving] = useState<readonly string[] | null>(null);
  const [removingRule, setRemovingRule] = useState<string | null>(null);
  const [leaving, setLeaving] = useState<"close" | "source" | null>(null);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  const update = useUpdateModel(model.id);
  const create = useCreateModel();
  const canvas = useRef<CanvasHandle>(null);

  const { definition, links } = history.present;
  const dirty = history.present !== saved;
  const graph = useMemo(() => structureOf(definition, known), [definition, known]);
  const open = useMemo(() => openLinks(definition, links), [definition, links]);
  const text = useMemo(() => ({ source: JSON.stringify(definition), format: "json" as const }), [definition]);
  const validation = useValidation(text);
  const errors = useMemo(() => validation.report?.errors ?? [], [validation.report]);
  const alerts = useMemo(() => {
    const marks = new Map<string, "error" | "warning">();
    for (const link of open) marks.set(link.target, "warning");
    for (const { path } of errors) {
      const id = nodeOf(path);
      if (id) marks.set(id, "error");
    }
    return marks;
  }, [errors, open]);

  const change = useCallback((edit: (doc: Doc) => Doc, tag: string | null = null) => {
    setProblem(null);
    setHistory((current) => record(current, edit(current.present), tag));
  }, []);
  const apply = useCallback(
    (outcome: Outcome) => {
      if (outcome.problem !== undefined) return setProblem(outcome.problem);
      const { pending, select } = outcome;
      change((doc) => ({
        definition: outcome.definition,
        links: pending ? [...doc.links.filter((link) => link.source !== pending.source || link.target !== pending.target), pending] : doc.links,
        moved: doc.moved,
      }));
      if (select) setSelection([select]);
    },
    [change],
  );
  const add = (kind: NewKind, at: Point) => {
    const added = addVariable(definition, kind, at);
    change((doc) => ({ ...doc, definition: added.definition }));
    setSelection([added.id]);
    setTool("select");
  };
  const onConnect = useCallback(
    (from: End, to: End, how: "flow" | "link") => {
      apply(connect(definition, from, to, how));
      setTool("select");
    },
    [apply, definition],
  );
  const rename = (from: string, to: string) => {
    const swap = (name: string) => (name === from ? to : name);
    change((doc) => ({
      ...doc,
      definition: renameVariable(doc.definition, from, to),
      links: doc.links.map((link) => ({ source: swap(link.source), target: swap(link.target) })),
    }));
    setSelection([to]);
  };
  const remove = (ids: readonly string[]) => {
    change((doc) => ({ ...doc, definition: removeVariables(doc.definition, ids) }));
    setSelection([]);
    setRemoving(null);
  };
  /** Parts can only be deleted in the source; variables that something uses ask first. */
  const askRemove = useCallback(
    (ids: readonly string[]) => {
      const variables = ids.filter((id) => graph.nodes.some((node) => node.id === id && !node.part && !node.computed));
      const rule = readRules(definition).find((item) => ids.includes(activeName(item.id)));
      if (variables.length === 0 && rule) return setRemovingRule(rule.id);
      if (variables.length === 0 && ids.some((id) => graph.nodes.some((node) => node.id === id && node.computed))) {
        return setProblem("This value is computed from a rule. Delete the rule instead.");
      }
      if (variables.length === 0) return setProblem("Modules, agents and processes are deleted in the source.");
      setRemoving(variables);
    },
    [graph, definition],
  );
  const step = useCallback((move: typeof undo) => {
    setProblem(null);
    setHistory((current) => move(current));
  }, []);

  // While the check still runs, saving goes ahead: the server refuses an invalid model by itself.
  const knownInvalid = validation.current && validation.report?.valid === false;
  const canSave = dirty && !saving && !knownInvalid;
  const save = useCallback(async () => {
    if (!canSave) return;
    const present = history.present;
    setSaving(true);
    setFailure(null);
    try {
      const patched = await api.patchModel(model, toSave(present.definition, model.definition, present.moved));
      if (model.builtin) {
        const copy = await create.mutateAsync(patched);
        setSaved(present);
        router.push(`/models/${encodeURIComponent(copy.id)}`);
      } else {
        const next = await update.mutateAsync(patched);
        setSaved(present);
        onSaved(next);
      }
    } catch (error) {
      setFailure(error);
    } finally {
      setSaving(false);
    }
  }, [canSave, history, model, create, update, router, onSaved]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (document.querySelector("dialog[open]")) return;
      const typing = (event.target as HTMLElement).closest("input, textarea, select") !== null;
      const command = event.ctrlKey || event.metaKey;
      const key = event.key.toLowerCase();
      if (command && key === "s") {
        event.preventDefault();
        void save();
      } else if (command && (key === "z" || key === "y")) {
        // Also inside fields: their text is part of the document, which has one history.
        event.preventDefault();
        step(key === "y" || event.shiftKey ? redo : undo);
      } else if (typing || command || event.altKey) {
        return;
      } else if (key === "delete" || key === "backspace") {
        if (selection.length === 0) return;
        event.preventDefault();
        askRemove(selection);
      } else if (key === "escape") {
        if (tool !== "select") setTool("select");
        else setSelection([]);
      } else {
        const found = TOOLS.find((item) => item.key === key);
        if (found) setTool(found.tool);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save, step, selection, tool, askRemove]);

  const leave = (how: "close" | "source") => {
    if (dirty) setLeaving(how);
    else if (how === "source") onOpenSource();
    else onClose();
  };
  const elsewhere = errors.filter(({ path }) => nodeOf(path) === null);
  const existing = selection.filter((id) => graph.nodes.some((node) => node.id === id));

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <LeaveGuard active={dirty} what="this model" />
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-panel px-3 py-2">
        <Palette tool={tool} onTool={setTool} onAdd={(kind) => add(kind, canvas.current?.centre() ?? { x: 0, y: 0 })} />
        <div className="mr-auto flex gap-0.5 border-l border-line pl-2">
          <Button variant="quiet" size="icon" aria-label="Undo" title="Undo (Ctrl+Z)" disabled={history.past.length === 0} onClick={() => step(undo)}>
            <Undo2 aria-hidden className="size-4" />
          </Button>
          <Button variant="quiet" size="icon" aria-label="Redo" title="Redo (Ctrl+Shift+Z)" disabled={history.future.length === 0} onClick={() => step(redo)}>
            <Redo2 aria-hidden className="size-4" />
          </Button>
          <Button
            variant="quiet"
            size="icon"
            aria-label="Arrange automatically"
            title="Arrange automatically"
            onClick={() => {
              change((doc) => ({ ...doc, definition: arrange(doc.definition), moved: true }));
              setTimeout(() => canvas.current?.fit(), 60);
            }}
          >
            <LayoutGrid aria-hidden className="size-4" />
          </Button>
        </div>
        <Button size="sm" onClick={() => leave("close")}>
          {dirty ? "Discard" : "Done"}
        </Button>
        <Button size="sm" variant="primary" disabled={!canSave} onClick={() => void save()}>
          {saving ? "Saving" : model.builtin ? "Save as my model" : "Save"}
        </Button>
      </div>
      {failure !== null && <ErrorNotice title="The model was not saved" error={failure} className="m-3" />}
      <div className="grid min-h-0 flex-1 lg:grid-cols-[minmax(0,1fr)_23rem] lg:grid-rows-[minmax(0,1fr)]">
        <div className="relative min-h-0 max-lg:h-[60dvh]">
          <EditorCanvas
            ref={canvas}
            graph={graph}
            links={open}
            alerts={alerts}
            tool={tool}
            selection={existing}
            onSelection={setSelection}
            onAdd={add}
            onConnect={onConnect}
            onMove={(places) => change((doc) => ({ ...doc, definition: moveNodes(doc.definition, places), moved: true }))}
            onRemove={askRemove}
            label={`Editor of the diagram of ${model.title}`}
          />
          <div className="pointer-events-none absolute inset-x-3 top-3 z-20 flex justify-center">
            {problem ? (
              <Notice tone="warn" className="pointer-events-auto max-w-lg shadow-md shadow-black/10">
                <span role="status">{problem}</span>
                <button type="button" className="ml-3 font-semibold underline underline-offset-4" onClick={() => setProblem(null)}>
                  Close
                </button>
              </Notice>
            ) : (
              tool !== "select" && (
                <p className="rounded-md border border-line bg-panel px-3 py-1.5 text-sm shadow-md shadow-black/10">
                  {TOOLS.find((item) => item.tool === tool)?.hint}
                </p>
              )
            )}
          </div>
        </div>
        <aside aria-label="Properties" className="flex min-h-0 flex-col border-line bg-panel max-lg:border-t lg:border-l">
          <div className="min-h-0 flex-1 overflow-y-auto">
            <Inspector
              definition={definition}
              selection={existing}
              issues={errors}
              links={open}
              onField={(id, field, value, tag) =>
                change((doc) => ({ ...doc, definition: setField(doc.definition, id, field, value) }), tag ?? null)
              }
              onTime={(field, value, tag) => change((doc) => ({ ...doc, definition: setTime(doc.definition, field, value) }), tag)}
              onRename={rename}
              onFlowEnd={(flow, end, stock) => apply(setFlowEnd(definition, flow, end, stock))}
              onRemove={askRemove}
              onSelect={(id) => setSelection([id])}
              onOpenSource={() => leave("source")}
              rules={{
                onAdd: (constant) => apply(addRule(definition, constant)),
                onChange: (rule, field, value, tag) =>
                  change((doc) => ({ ...doc, definition: setRuleField(doc.definition, rule, field, value) }), tag ?? null),
                onRename: (from, to) => {
                  change((doc) => ({ ...doc, definition: renameRule(doc.definition, from, to) }));
                  setSelection([activeName(to)]);
                },
                onRemove: setRemovingRule,
              }}
            />
          </div>
          <Status
            errors={errors.length}
            elsewhere={elsewhere}
            checked={validation.current && validation.report !== undefined}
            unreachable={validation.error !== null}
            onSelect={() => {
              const [first] = [...alerts].find(([, mark]) => mark === "error") ?? [];
              if (first) setSelection([first]);
            }}
          />
        </aside>
      </div>
      {removing && (
        <RemoveDialog definition={definition} ids={removing} onConfirm={() => remove(removing)} onClose={() => setRemoving(null)} />
      )}
      {removingRule && (
        <RemoveRuleDialog
          definition={definition}
          rule={removingRule}
          onConfirm={() => {
            change((doc) => ({ ...doc, definition: removeRule(doc.definition, removingRule) }));
            setSelection([]);
            setRemovingRule(null);
          }}
          onClose={() => setRemovingRule(null)}
        />
      )}
      {leaving && (
        <ConfirmDialog
          title="Discard your changes?"
          body="The changes made in the diagram since the last save will be lost."
          action="Discard"
          keep="Keep editing"
          busy={false}
          onConfirm={() => (leaving === "source" ? onOpenSource() : onClose())}
          onClose={() => setLeaving(null)}
        />
      )}
    </div>
  );
}

/** Result of the check of the whole model, below the properties. */
function Status({
  errors,
  elsewhere,
  checked,
  unreachable,
  onSelect,
}: {
  errors: number;
  elsewhere: Parameters<typeof IssueList>[0]["issues"];
  checked: boolean;
  unreachable: boolean;
  onSelect: () => void;
}) {
  return (
    <div aria-live="polite" className="max-h-44 overflow-y-auto border-t border-line bg-sunken px-4 py-2.5 text-sm">
      {unreachable ? (
        <p className="text-bad">The model could not be checked, so it cannot be saved.</p>
      ) : !checked ? (
        <p className="text-muted">Checking the model</p>
      ) : errors === 0 ? (
        <p className="font-semibold text-good">The model is valid</p>
      ) : (
        <>
          <button type="button" className="font-semibold text-bad underline-offset-4 hover:underline" onClick={onSelect}>
            {plural(errors, "error")} to solve before saving
          </button>
          {elsewhere.length > 0 && <IssueList issues={elsewhere} />}
        </>
      )}
    </div>
  );
}

function RemoveDialog({
  definition,
  ids,
  onConfirm,
  onClose,
}: {
  definition: Definition;
  ids: readonly string[];
  onConfirm: () => void;
  onClose: () => void;
}) {
  const uses = useMemo(() => {
    const own = new Set(ids);
    return ids.flatMap((id) => findUses(definition, id)).filter((use) => !own.has(use.path.split(".")[1] ?? ""));
  }, [definition, ids]);
  const equations = [...new Set(uses.filter((use) => use.inEquation).map((use) => use.path))];
  const lists = [...new Set(uses.filter((use) => !use.inEquation).map((use) => use.path))];
  const name = ids.length === 1 ? humanize(ids[0]!) : plural(ids.length, "variable");
  return (
    <ConfirmDialog
      title={`Delete ${name}?`}
      body={uses.length === 0 ? "Nothing else uses it. You can undo this." : "It is used in other places. You can undo this."}
      action="Delete"
      busy={false}
      onConfirm={onConfirm}
      onClose={onClose}
    >
      {equations.length > 0 && <UseList title="These equations will need a change:" paths={equations} />}
      {lists.length > 0 && <UseList title="It will be removed from:" paths={lists} />}
    </ConfirmDialog>
  );
}

function RemoveRuleDialog({ definition, rule, onConfirm, onClose }: { definition: Definition; rule: string; onConfirm: () => void; onClose: () => void }) {
  const uses = findUses(definition, activeName(rule));
  const paths = (inEquation: boolean) => [...new Set(uses.filter((use) => use.inEquation === inEquation).map((use) => use.path))];
  return (
    <ConfirmDialog
      title={`Delete the rule ${readRules(definition).find((item) => item.id === rule)?.label ?? rule}?`}
      body="Its constants then keep their normal value all the time. You can undo this."
      action="Delete"
      busy={false}
      onConfirm={onConfirm}
      onClose={onClose}
    >
      {paths(true).length > 0 && <UseList title="These equations will need a change:" paths={paths(true)} />}
      {paths(false).length > 0 && <UseList title="It will be removed from:" paths={paths(false)} />}
    </ConfirmDialog>
  );
}

function UseList({ title, paths }: { title: string; paths: readonly string[] }) {
  return (
    <div className="mt-3 text-sm">
      <p className="font-semibold">{title}</p>
      <ul className="mt-1 max-h-32 overflow-y-auto font-mono text-[0.8125rem]">
        {paths.map((path) => (
          <li key={path}>{path}</li>
        ))}
      </ul>
    </div>
  );
}
