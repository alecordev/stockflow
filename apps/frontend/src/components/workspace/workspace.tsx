"use client";

import { Copy, FileSpreadsheet, Gamepad2 } from "lucide-react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ModelDetail } from "@/lib/api";
import { readConstants, readScenarios } from "@/lib/definition";
import { useDuplicateModel } from "@/lib/queries";
import { fitSettings, type RunIntent, type RunSettings } from "@/lib/run-settings";
import { Button, ButtonLink } from "../ui/button";
import { Loading, Notice } from "../ui/feedback";
import { LeaveGuard } from "../ui/leave-guard";
import { Segmented } from "../ui/segmented";
import { MapsMenu } from "../maps/maps-menu";
import { ExportError, ExportMenu, useExport } from "./export-menu";
import { RunPanel } from "./run-panel";
import { SourceView } from "./source-view";
import { VersionsView } from "./versions-view";
import { WithModel } from "./with-model";

const StructureView = dynamic(() => import("./structure-view").then((module) => module.StructureView), {
  ssr: false,
  loading: () => <Loading what="diagram" />,
});

const LiveView = dynamic(() => import("./live-view").then((module) => module.LiveView), {
  ssr: false,
  loading: () => <Loading what="live results" />,
});
const EquationsView = dynamic(() => import("./equations-view").then((module) => module.EquationsView), {
  ssr: false,
  loading: () => <Loading what="equations" />,
});
const ModelEditor = dynamic(() => import("../model-editor/model-editor").then((module) => module.ModelEditor), {
  ssr: false,
  loading: () => <Loading what="editor" />,
});

type Start = { preset: Record<string, number>; intent?: RunIntent | null };

export function Workspace({ id, preset, intent }: { id: string } & Start) {
  return <WithModel id={id}>{(model) => <LoadedWorkspace model={model} preset={preset} intent={intent} />}</WithModel>;
}

type View = "diagram" | "live" | "equations" | "source" | "versions";
const VIEWS = [
  { value: "diagram", label: "Diagram" },
  { value: "live", label: "Live" },
  { value: "equations", label: "Equations" },
  { value: "source", label: "Source" },
  { value: "versions", label: "Versions" },
] as const;

function LoadedWorkspace({ model, preset, intent }: { model: ModelDetail } & Start) {
  const [view, setView] = useState<View>("diagram");
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(model.source);
  // The stored text from which the draft started.
  const [base, setBase] = useState(model.source);
  // The source editor keeps its own text; a new key starts it again with text from elsewhere.
  const [revision, setRevision] = useState(0);
  const [chosen, setChosen] = useState<RunSettings>({ overrides: preset, scenarios: ["base"], time: {}, seed: undefined });
  const dirty = draft !== model.source;
  // The model can change elsewhere, for example in another tab. Untouched text follows it; edited text stays.
  if (model.source !== base && (draft === base || draft === model.source)) {
    setBase(model.source);
    if (draft === base) {
      setDraft(model.source);
      setRevision((value) => value + 1);
    }
  }
  const outdated = dirty && model.source !== base && draft !== base;
  const duplicate = useDuplicateModel();
  const exporting = useExport(model);
  const router = useRouter();
  const constants = useMemo(() => readConstants(model.definition), [model.definition]);
  const scenarios = useMemo(() => readScenarios(model.definition), [model.definition]);
  const settings = useMemo(() => fitSettings(chosen, constants, scenarios), [chosen, constants, scenarios]);

  useEffect(() => {
    document.title = `${model.title}, Stockflow`;
  }, [model.title]);

  // Something new to look at. It opens at once, but never at the price of unsaved text.
  const [offer, setOffer] = useState<{ href: string; what: string } | null>(null);
  const unsaved = useRef(dirty);
  useEffect(() => {
    unsaved.current = dirty;
  }, [dirty]);
  const open = (href: string, what: string) => {
    if (unsaved.current) setOffer({ href, what });
    else router.push(href);
  };

  const replaceText = (next: ModelDetail) => {
    setDraft(next.source);
    setBase(next.source);
    setRevision((value) => value + 1);
  };
  const panel = (shown: View) => (view === shown ? "flex min-h-0 flex-1 flex-col" : "hidden");

  return (
    <div className="flex flex-1 flex-col lg:h-[calc(100dvh-3.5625rem)] lg:flex-none">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line bg-panel px-4 py-3 sm:px-6">
        <div className="mr-auto min-w-0 max-w-[75ch]">
          <h1 className="text-xl">{model.title}</h1>
          {model.description && !editing && <p className="line-clamp-2 text-sm text-muted">{model.description}</p>}
        </div>
        {!editing && (
          <>
            <Segmented label="View" options={VIEWS} value={view} onChange={setView} />
            <div className="flex flex-wrap gap-2">
              <ButtonLink href={`/models/${encodeURIComponent(model.id)}/play`}>
                <Gamepad2 aria-hidden className="size-4" /> Play
              </ButtonLink>
              <ButtonLink href={`/models/${encodeURIComponent(model.id)}/data`}>
                <FileSpreadsheet aria-hidden className="size-4" /> Add measurements
              </ButtonLink>
              <MapsMenu model={model} unsaved={dirty} onSaved={replaceText} />
              <ExportMenu model={model} work={exporting} />
              <Button
                disabled={duplicate.isPending}
                onClick={() =>
                  duplicate.mutate(model.id, { onSuccess: (copy) => open(`/models/${encodeURIComponent(copy.id)}`, "The copy is ready.") })
                }
              >
                <Copy aria-hidden className="size-4" /> Duplicate
              </Button>
            </div>
          </>
        )}
      </header>
      {duplicate.isError && <Notice tone="bad" className="m-3">Could not duplicate. {duplicate.error.message}</Notice>}
      <ExportError work={exporting} />
      <LeaveGuard active={dirty} what="this model" />
      {offer && (
        <Notice tone="info" className="m-3">
          <p>{offer.what} Your changes to this model are not saved yet, so this page stays open.</p>
          <ButtonLink size="sm" className="mt-2" href={offer.href}>
            Open it
          </ButtonLink>
        </Notice>
      )}
      {outdated && (
        <Notice tone="warn" className="m-3">
          <p>This model was changed elsewhere. Saving replaces that version; it remains under Versions.</p>
          <Button size="sm" className="mt-2" onClick={() => replaceText(model)}>
            Drop my changes and load it
          </Button>
        </Notice>
      )}
      {editing ? (
        <ModelEditor
          model={model}
          onSaved={replaceText}
          onClose={() => setEditing(false)}
          onOpenSource={() => {
            setEditing(false);
            setView("source");
          }}
        />
      ) : (
        <div className="grid min-h-0 flex-1 lg:grid-cols-[minmax(0,1fr)_23rem] lg:grid-rows-[minmax(0,1fr)]">
          <div className={`flex min-h-0 min-w-0 flex-col ${view === "live" ? "max-lg:contents" : ""}`}>
            {/* Diagram and source stay mounted, so that they keep their place and undo history. */}
            <div className={panel("diagram")}>
              <StructureView key={model.updated_at} model={model} unsaved={dirty} onEdit={() => setEditing(true)} />
            </div>
            {view === "live" && <LiveView model={model} settings={settings} scenarios={scenarios} onOpen={open} />}
            {view === "equations" && <EquationsView model={model} overrides={settings.overrides} />}
            <div className={panel("source")}>
              <SourceView key={revision} model={model} draft={draft} dirty={dirty} onDraft={setDraft} onSaved={(sent, saved) => {
                setBase(saved);
                // What was typed while saving stays, and stays unsaved.
                setDraft((current) => (current === sent ? saved : current));
              }} />
            </div>
            {view === "versions" && <VersionsView model={model} unsaved={dirty} onRestored={replaceText} />}
          </div>
          <aside aria-label="Run settings" className="flex min-h-0 flex-col border-line bg-panel max-lg:border-t lg:border-l">
            <RunPanel
              key={model.updated_at}
              model={model}
              constants={constants}
              scenarios={scenarios}
              settings={settings}
              onSettings={setChosen}
              unsaved={dirty}
              onOpen={open}
              intent={intent}
            />
          </aside>
        </div>
      )}
    </div>
  );
}
