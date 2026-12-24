"use client";

import { FileUp, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useMemo, useRef, useState } from "react";
import type { Definition, ModelDetail } from "@/lib/api";
import { matchOutlines, outlinesFor, rankProperties, readGeoJson, rowBelow, type GeoFile } from "@/lib/geojson";
import { entryName } from "@/lib/game";
import { plural } from "@/lib/format";
import { dimensionsOf, fitProjection, mapChoices, mapProblems, newMap, readMap, readMaps, removeEntry, ringsPath, writeMap, type MapDraft, type Position } from "@/lib/maps";
import { humanize } from "@/lib/names";
import { useSaveDefinition } from "@/lib/queries";
import { asRecord, asText } from "@/lib/references";
import { SECTIONS } from "@/lib/structure";
import { Button } from "../ui/button";
import { ConfirmDialog } from "../ui/confirm-dialog";
import { Dialog } from "../ui/dialog";
import { ErrorNotice, Notice } from "../ui/feedback";
import { Field, NumberInput, Select, TextInput } from "../ui/field";
import { useWidth } from "./map-view";

function labelIn(definition: Definition, id: string): string {
  for (const section of Object.values(SECTIONS)) {
    const label = asText(asRecord(asRecord(definition[section])[id]).label);
    if (label) return label;
  }
  return humanize(id);
}

/** Creates or changes one map in the text of the model. */
export function MapDialog({
  model,
  name,
  onSaved,
  onClose,
}: {
  model: ModelDetail;
  name: string | null;
  onSaved: (model: ModelDetail) => void;
  onClose: () => void;
}) {
  const router = useRouter();
  const { definition } = model;
  const [draft, setDraft] = useState<MapDraft>(() => (name === null ? newMap(definition) : readMap(definition, name)));
  const [checked, setChecked] = useState(false);
  const [removing, setRemoving] = useState(false);
  const save = useSaveDefinition(model);
  const problems = checked ? mapProblems(draft) : {};
  const choices = useMemo(() => mapChoices(definition, draft.dimension), [definition, draft.dimension]);
  const elements = Object.keys(draft.places);
  const change = (next: Partial<MapDraft>) => setDraft((current) => ({ ...current, ...next }));
  const place = (id: string, at: MapDraft["places"][string]) => setDraft((current) => ({ ...current, places: { ...current.places, [id]: at } }));
  const store = (next: Definition) =>
    save.mutate(next, {
      onSuccess: (saved) => {
        onClose();
        if (saved.id === model.id) onSaved(saved);
        else router.push(`/models/${encodeURIComponent(saved.id)}`);
      },
    });
  const submit = () => {
    setChecked(true);
    if (Object.keys(mapProblems(draft)).length > 0) return;
    const id = name ?? entryName(draft.title, readMaps(definition).map((map) => map.name), "map");
    store(writeMap(definition, id, draft));
  };
  const variables = (label: string, field: "color" | "size" | "flows", ids: readonly string[], none?: string, hint?: string) => (
    <Field label={label} hint={hint}>
      <Select value={draft[field]} onChange={(event) => change({ [field]: event.target.value })}>
        {none && <option value="">{none}</option>}
        {ids.map((id) => (
          <option key={id} value={id}>
            {labelIn(definition, id)}
          </option>
        ))}
      </Select>
    </Field>
  );
  const dimensions = Object.entries(dimensionsOf(definition)).filter(([id]) => id === draft.dimension || mapChoices(definition, id).values.length > 0);

  return (
    <Dialog title={name === null ? "New map" : "Edit map"} onClose={onClose} className="w-[min(64rem,calc(100vw-2rem))]">
      <form
        className="flex flex-col gap-5"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Title" hint={problems.title}>
            <TextInput autoFocus value={draft.title} aria-invalid={problems.title !== undefined || undefined} onChange={(event) => change({ title: event.target.value })} />
          </Field>
          <Field label="Places are the elements of">
            <Select value={draft.dimension} onChange={(event) => setDraft({ ...newMap(definition, event.target.value), title: draft.title })}>
              {dimensions.map(([id, names]) => (
                <option key={id} value={id}>
                  {humanize(id)} ({names.length})
                </option>
              ))}
            </Select>
          </Field>
          {variables("Colour shows", "color", choices.values, undefined, problems.color)}
          {variables("Circle area shows", "size", choices.values, "Nothing")}
          {choices.flows.length > 0 && variables("Arrows show", "flows", choices.flows, "Nothing")}
          <Field label="Positions are">
            <Select value={draft.coordinates} onChange={(event) => change({ coordinates: event.target.value as MapDraft["coordinates"] })}>
              <option value="plane">On a plane, in any unit</option>
              <option value="geographic">Longitude and latitude</option>
            </Select>
          </Field>
        </div>
        <div className="grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[minmax(0,1fr)_22rem]">
          <Preview draft={draft} onPlace={place} />
          <div className="flex min-w-0 flex-col gap-3">
            <PlaceTable draft={draft} elements={elements} onPlace={place} />
            {problems.places && <Notice tone="bad">{problems.places}</Notice>}
          </div>
        </div>
        <Outlines draft={draft} onChange={change} />
        {save.isError && <ErrorNotice title="The map was not saved" error={save.error} />}
        <div className="flex flex-wrap items-center justify-end gap-2">
          {name !== null && (
            <Button variant="danger" className="mr-auto" onClick={() => setRemoving(true)}>
              <Trash2 aria-hidden className="size-4" /> Delete map
            </Button>
          )}
          {model.builtin && <p className="text-sm text-muted">Examples stay as they are: this saves a copy.</p>}
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" disabled={save.isPending}>
            {save.isPending ? "Saving" : model.builtin ? "Save as my model" : "Save map"}
          </Button>
        </div>
      </form>
      {removing && (
        <ConfirmDialog
          title="Delete this map?"
          body="It is removed from the model. Runs that are finished keep it."
          action="Delete map"
          busy={save.isPending}
          error={save.error?.message}
          onConfirm={() => store(removeEntry(definition, "maps", name!))}
          onClose={() => setRemoving(false)}
        />
      )}
    </Dialog>
  );
}

function PlaceTable({ draft, elements, onPlace }: { draft: MapDraft; elements: readonly string[]; onPlace: (id: string, at: MapDraft["places"][string]) => void }) {
  const [across, up] = draft.coordinates === "geographic" ? ["Longitude", "Latitude"] : ["x", "y"];
  return (
    <div className="max-h-80 overflow-y-auto rounded-md border border-line">
      <table className="w-full text-sm">
        <caption className="sr-only">Positions</caption>
        <thead className="sticky top-0 z-10 bg-panel text-left">
          <tr>
            <th scope="col" className="px-3 py-1.5 font-semibold">Place</th>
            <th scope="col" className="px-1 py-1.5 font-semibold">{across}</th>
            <th scope="col" className="py-1.5 pr-3 pl-1 font-semibold">{up}</th>
          </tr>
        </thead>
        <tbody>
          {elements.map((id) => {
            const [x, y] = draft.places[id]!;
            return (
              <tr key={id} className="border-t border-line">
                <th scope="row" className="px-3 py-1 text-left font-normal wrap-anywhere">{humanize(id)}</th>
                <td className="w-24 px-1 py-1">
                  <NumberInput className="!h-8" aria-label={`${humanize(id)}, ${across}`} value={x} onChange={(next) => onPlace(id, [next, y])} />
                </td>
                <td className="w-24 py-1 pr-3 pl-1">
                  <NumberInput className="!h-8" aria-label={`${humanize(id)}, ${up}`} value={y} onChange={(next) => onPlace(id, [x, next])} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const PREVIEW = { height: 320, margin: 36 };

/** The places as they will stand. The view keeps still while one is dragged, or it would run away from the pointer. */
function Preview({ draft, onPlace }: { draft: MapDraft; onPlace: (id: string, at: Position) => void }) {
  const [frame, width] = useWidth();
  const places = Object.entries(draft.places).filter((entry): entry is [string, Position] => entry[1][0] !== undefined && entry[1][1] !== undefined);
  const fitted = useMemo(() => {
    const points = [...Object.values(draft.places).filter((at): at is Position => at[0] !== undefined && at[1] !== undefined), ...Object.values(draft.shapes).flat(2)];
    return { projection: fitProjection(points, draft.coordinates, { width, ...PREVIEW }), extent: points };
  }, [draft.places, draft.shapes, draft.coordinates, width]);
  const [held, setHeld] = useState<{ id: string; projection: typeof fitted.projection } | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const { to, from } = held?.projection ?? fitted.projection;
  // Enough digits for a hundredth of a pixel, and no more in the file.
  const [a, b] = [from([0, 0]), from([1, 0])];
  const digits = Math.min(8, Math.max(0, 1 - Math.floor(Math.log10(Math.abs(b[0] - a[0]) || 1))));
  const put = (id: string, pixel: Position) => {
    const inside: Position = [Math.min(width - 6, Math.max(6, pixel[0])), Math.min(PREVIEW.height - 6, Math.max(6, pixel[1]))];
    onPlace(id, from(inside).map((value) => Number(value.toFixed(digits))) as Position);
  };
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div ref={frame} className="overflow-hidden rounded-md border border-line bg-sunken">
        {width > 0 && (
          <svg ref={svg} width={width} height={PREVIEW.height} role="group" aria-label="Preview of the map" className="block">
            {Object.entries(draft.shapes).map(([id, rings]) => (
              <path key={id} d={ringsPath(rings, to)} fillRule="evenodd" className="fill-water-fill stroke-line-strong" strokeWidth={1} />
            ))}
            {places.map(([id, at]) => {
              const [x, y] = to(at);
              return (
                <g
                  key={id}
                  tabIndex={0}
                  role="button"
                  aria-label={`${humanize(id)}. Move it with the arrow keys.`}
                  className="cursor-grab touch-none outline-none active:cursor-grabbing [&:focus-visible>circle]:stroke-dye [&:focus-visible>circle]:stroke-[3]"
                  onPointerDown={(event) => {
                    if (event.button !== 0) return;
                    event.currentTarget.setPointerCapture(event.pointerId);
                    setHeld({ id, projection: fitted.projection });
                  }}
                  onPointerMove={(event) => {
                    if (held?.id !== id) return;
                    const box = svg.current!.getBoundingClientRect();
                    put(id, [event.clientX - box.left, event.clientY - box.top]);
                  }}
                  onPointerUp={() => setHeld(null)}
                  onPointerCancel={() => setHeld(null)}
                  onKeyDown={(event) => {
                    const step = event.shiftKey ? 20 : 4;
                    const move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[event.key];
                    if (!move) return;
                    event.preventDefault();
                    if (!held) setHeld({ id, projection: fitted.projection });
                    put(id, [x + move[0]!, y + move[1]!]);
                  }}
                  onBlur={() => setHeld(null)}
                >
                  <circle cx={x} cy={y} r={16} fill="transparent" />
                  <circle cx={x} cy={y} r={7} className="fill-water stroke-panel" strokeWidth={2} />
                  <text x={x} y={y + 23} textAnchor="middle" className="pointer-events-none fill-ink text-[13px] font-semibold stroke-panel" strokeWidth={3.5} paintOrder="stroke" strokeLinejoin="round">
                    {humanize(id)}
                  </text>
                </g>
              );
            })}
          </svg>
        )}
      </div>
      <p className="text-sm text-muted">Drag a place, or select it and use the arrow keys.</p>
    </div>
  );
}

/** Outlines from a file of the user. It is read here, in the browser, and never sent as it is. */
function Outlines({ draft, onChange }: { draft: MapDraft; onChange: (next: Partial<MapDraft>) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<GeoFile | null>(null);
  const [property, setProperty] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const elements = Object.keys(draft.places).map((name) => ({ name, label: humanize(name) }));
  const ranked = file ? rankProperties(file.outlines, elements) : [];
  const matches = file && property ? matchOutlines(file.outlines, property, elements) : null;
  const missing = elements.filter(({ name }) => !matches?.has(name));
  const shapes = Object.keys(draft.shapes).length;
  const read = async (chosen: File) => {
    setFailure(null);
    setFile(null);
    try {
      if (chosen.size > 60e6) throw new Error("This file is larger than 60 MB. Use one with less detail.");
      const next = readGeoJson(await chosen.text());
      setFile(next);
      setProperty(rankProperties(next.outlines, elements)[0]?.property ?? "");
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error));
    }
  };
  const use = () => {
    if (!file || !matches) return;
    const { shapes: found, places } = outlinesFor(file.outlines, matches);
    const coordinates = file.geographic ? "geographic" : "plane";
    // Positions in another system would lie far away from the outlines.
    const others = Object.keys(draft.shapes).length === 0 && coordinates !== draft.coordinates ? rowBelow(missing.map((item) => item.name), places) : {};
    onChange({ shapes: { ...draft.shapes, ...found }, places: { ...draft.places, ...others, ...places }, coordinates });
    setFile(null);
  };
  return (
    <section aria-label="Outlines" className="flex flex-col gap-3 border-t border-line pt-4 text-sm">
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="mr-auto">
          Outlines
          <span className="ml-2 font-normal text-muted">{shapes === 0 ? "none, places are circles" : plural(shapes, "place has one", "places have one")}</span>
        </h3>
        {shapes > 0 && (
          <Button size="sm" onClick={() => onChange({ shapes: {} })}>
            Remove outlines
          </Button>
        )}
        <Button size="sm" onClick={() => input.current?.click()}>
          <FileUp aria-hidden className="size-4" /> Import from a GeoJSON file
        </Button>
        <input
          ref={input}
          type="file"
          accept=".geojson,.json,application/geo+json,application/json"
          aria-label="GeoJSON file"
          className="hidden"
          onChange={(event) => {
            const [chosen] = event.target.files ?? [];
            // Lets the same file be chosen again after it was changed.
            event.target.value = "";
            if (chosen) void read(chosen);
          }}
        />
      </div>
      {failure && <Notice tone="bad">{failure}</Notice>}
      {file && (
        <div className="flex flex-col gap-3 rounded-md border border-line bg-sunken p-3">
          <p>
            The file has {plural(file.outlines.length, "area")}
            {file.skipped > 0 && ` and ${file.skipped} other objects, which are left out`}.
          </p>
          {ranked.length === 0 ? (
            <Notice tone="warn">Its areas have no names, so they cannot be matched to places.</Notice>
          ) : (
            <>
              <div className="max-w-sm">
                <Field label="Property with the name of the place">
                  <Select value={property} onChange={(event) => setProperty(event.target.value)}>
                    {ranked.map((item) => (
                      <option key={item.property} value={item.property}>
                        {item.property} ({item.matched} of {elements.length} match)
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
              {missing.length > 0 && (
                <p>
                  No area has the name of {missing.slice(0, 8).map((item) => item.label).join(", ")}
                  {missing.length > 8 && ` and ${missing.length - 8} more`}. Capitals, accents and punctuation do not matter.
                </p>
              )}
              <div className="flex gap-2">
                <Button size="sm" variant="primary" disabled={!matches || matches.size === 0} onClick={use}>
                  Use {plural(matches?.size ?? 0, "outline")}
                </Button>
                <Button size="sm" onClick={() => setFile(null)}>
                  Cancel
                </Button>
              </div>
              <p className="text-muted">Matching places move to the middle of their area; drag the others to where they belong. Outlines are simplified to keep the model small.</p>
            </>
          )}
        </div>
      )}
    </section>
  );
}
