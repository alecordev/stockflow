"use client";

import { Map as MapIcon, Plus } from "lucide-react";
import dynamic from "next/dynamic";
import { useMemo, useState } from "react";
import type { ModelDetail } from "@/lib/api";
import { dimensionsOf, mapChoices, readMaps } from "@/lib/maps";
import { Menu, menuItemClass } from "../ui/menu";

const MapDialog = dynamic(() => import("./map-dialog").then((module) => module.MapDialog), { ssr: false });

/** Maps of a model. Only models with arrays can have one, because the places are the elements of a dimension. */
export function MapsMenu({ model, unsaved, onSaved }: { model: ModelDetail; unsaved: boolean; onSaved: (model: ModelDetail) => void }) {
  const { definition } = model;
  const maps = useMemo(() => readMaps(definition), [definition]);
  const possible = useMemo(() => Object.keys(dimensionsOf(definition)).some((id) => mapChoices(definition, id).values.length > 0), [definition]);
  /** Name of the map in the dialog; an empty name is a new map. */
  const [open, setOpen] = useState<string | null>(null);
  if (!possible) return null;
  return (
    <>
      <Menu label="Maps" icon={<MapIcon aria-hidden className="size-4" />}>
        {maps.map(({ name, title }) => (
          <button key={name} type="button" className={menuItemClass} disabled={unsaved} onClick={() => setOpen(name)}>
            {title}
          </button>
        ))}
        <button type="button" className={menuItemClass} disabled={unsaved} onClick={() => setOpen("")}>
          <Plus aria-hidden className="size-4" /> New map
        </button>
        {unsaved && <p className="max-w-52 px-3 py-2 text-sm text-muted">Save or discard your changes in the source first.</p>}
      </Menu>
      {open !== null && <MapDialog model={model} name={open || null} onSaved={onSaved} onClose={() => setOpen(null)} />}
    </>
  );
}
