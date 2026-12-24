"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import type { Definition, ModelDetail } from "@/lib/api";
import { entryName, readDashboards, titleDashboard, writeSavedDashboard, type Dashboard, type SavedDashboard } from "@/lib/game";
import { removeEntry } from "@/lib/maps";
import { useSaveDefinition } from "@/lib/queries";
import { Button } from "../ui/button";
import { ConfirmDialog } from "../ui/confirm-dialog";
import { Dialog } from "../ui/dialog";
import { ErrorNotice } from "../ui/feedback";
import { Field, TextInput } from "../ui/field";

type Work = "save" | "rename" | "delete";

/** Keeps dashboards in the text of the model, so that everybody who opens it can choose them. */
export function SavedDashboards({
  model,
  board,
  current,
  changed,
  onOpen,
}: {
  model: ModelDetail;
  board: Dashboard;
  current: SavedDashboard | null;
  /** The present choice differs from the saved one. */
  changed: boolean;
  onOpen: (name: string | null) => void;
}) {
  const router = useRouter();
  const save = useSaveDefinition(model);
  const [work, setWork] = useState<Work | null>(null);
  const [title, setTitle] = useState("");
  const { definition } = model;
  const names = readDashboards(definition).map((item) => item.name);
  const store = (next: Definition, open: string | null) =>
    save.mutate(next, {
      onSuccess: (saved) => {
        setWork(null);
        // An example is saved as a copy, which then goes on with this dashboard.
        if (saved.id !== model.id) router.push(`/models/${encodeURIComponent(saved.id)}/play${open ? `?dashboard=${encodeURIComponent(open)}` : ""}`);
        else onOpen(open);
      },
    });
  const begin = (next: Work) => {
    save.reset();
    setTitle(next === "rename" ? (current?.title ?? "") : "");
    setWork(next);
  };
  const submit = () => {
    const wanted = title.trim();
    if (work === "rename" && current) return store(titleDashboard(definition, current.name, wanted), current.name);
    const name = entryName(wanted, names, "dashboard");
    store(writeSavedDashboard(definition, name, wanted, board), name);
  };
  return (
    <>
      {current && changed && (
        <Button disabled={save.isPending} onClick={() => store(writeSavedDashboard(definition, current.name, current.title, board), current.name)}>
          {save.isPending && work === null ? "Saving" : `Save changes to “${current.title}”`}
        </Button>
      )}
      <Button onClick={() => begin("save")}>Save as a new dashboard</Button>
      {current && (
        <>
          <Button variant="quiet" onClick={() => begin("rename")}>
            Rename
          </Button>
          <Button variant="quiet" onClick={() => begin("delete")}>
            Delete
          </Button>
        </>
      )}
      {save.isError && work === null && <ErrorNotice title="The dashboard was not saved" error={save.error} className="w-full" />}
      {(work === "save" || work === "rename") && (
        <Dialog title={work === "save" ? "Save as a new dashboard" : "Rename the dashboard"} onClose={() => setWork(null)}>
          <form
            className="flex flex-col gap-4"
            onSubmit={(event) => {
              event.preventDefault();
              submit();
            }}
          >
            <Field label="Title">
              <TextInput autoFocus required value={title} onChange={(event) => setTitle(event.target.value)} />
            </Field>
            {model.builtin && <p className="text-sm text-muted">Examples stay as they are: this saves a copy of the model and opens it.</p>}
            {save.isError && <ErrorNotice title="The dashboard was not saved" error={save.error} />}
            <div className="flex justify-end gap-2">
              <Button onClick={() => setWork(null)}>Cancel</Button>
              <Button type="submit" variant="primary" disabled={title.trim() === "" || save.isPending}>
                {save.isPending ? "Saving" : "Save"}
              </Button>
            </div>
          </form>
        </Dialog>
      )}
      {work === "delete" && current && (
        <ConfirmDialog
          title={`Delete “${current.title}”?`}
          body={`The dashboard is removed from the model${model.builtin ? ". Examples stay as they are, so this saves a copy" : ""}. Links that name it show another one.`}
          action="Delete dashboard"
          busy={save.isPending}
          error={save.error?.message}
          onConfirm={() => store(removeEntry(definition, "dashboards", current.name), null)}
          onClose={() => setWork(null)}
        />
      )}
    </>
  );
}
