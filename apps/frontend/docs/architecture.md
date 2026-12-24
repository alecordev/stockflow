# Frontend architecture

## Request path

```
browser  ->  Next.js  /api/v1/[...path]  ->  BACKEND_URL/api/v1/...
```

`src/app/api/v1/[...path]/route.ts` streams request and response bodies. It is a route handler
because rewrites in `next.config.ts` are fixed at build time in standalone output. Event streams get
`no-transform`, which stops compression from holding events back.

Pages are static shells. All data is loaded in the browser through TanStack Query. Pages of a model load it with
`WithModel`, which also handles a missing model and one whose text this version refuses (`problems`).

## Source layout

| Path | Content |
|---|---|
| `src/app` | Routes, theme tokens (`globals.css`), API proxy, `/healthz` |
| `src/lib/api.ts` | API types, client, error parsing. The only module that knows URLs |
| `src/lib/queries.ts` | Query keys, queries, mutations, live run updates |
| `src/lib/layout.ts` | Diagram layout and edge geometry |
| `src/lib/expression.ts`, `references.ts` | Names inside expressions; where a variable is used |
| `src/lib/structure.ts` | Reads a definition as a graph of variables and parts (modules, agents, processes) |
| `src/lib/model-edit.ts`, `history.ts`, `table.ts` | Editing operations, undo and redo, points of table functions |
| `src/lib/run-settings.ts` | Settings beside a model, shared by normal and live runs and carried in links |
| `src/lib/game.ts` | Turns and decisions of a game, dashboards in the address and in the model |
| `src/lib/rules.ts` | Rules in words, the variables that they become, their active periods |
| `src/lib/maps.ts`, `geojson.ts` | Projection, scales and arrows of maps; reading and simplifying outlines |
| `src/lib/stories.ts`, `markdown.ts` | Blocks of a story and their order; its text as a tree |
| `src/lib/dominance.ts`, `causes.ts`, `equilibrium.ts`, `policy.ts`, `compare.ts`, `diff.ts` | Preparation of these results for display |
| `src/lib/dates.ts` | Calendar of a model or a result, date ticks, times in words |
| `src/lib/measurements.ts` | Import form for measured data; reads points out of a model text |
| `src/lib/forecast.ts`, `discovery.ts`, `information.ts`, `tipping.ts` | Verdicts, sentences and geometry for these results |
| `src/lib/playback.ts` | Playback clock, interpolation, levels |
| `src/lib/panels.ts` | Turns chart definitions and scenarios into chart panels |
| `src/lib/definition.ts`, `specs.ts` | Reads constants, scenarios and time; builds run definitions |
| `src/components/diagram` | React Flow nodes and edges, animator, library drawing |
| `src/components/charts` | ECharts wrapper, options, legend, playback veil |
| `src/components/model-editor` | Diagram editor: canvas, tools, inspector, table editor |
| `src/components/workspace` | Model page: diagram, live, equations, source, versions, run panel |
| `src/components/results` | Run page: playback, charts, loops and causes, one view for each kind of run |
| `src/components/data` | Page *Add measurements* |
| `src/components/stories`, `maps`, `rules` | Stories: list, reading view, editor; map view and dialog; list of rules |
| `src/components/compare`, `game` | Comparison of runs; play page |
| `tests/unit`, `tests/mock-server` | Unit tests; mock API that follows the contract |

Files in `src/lib` other than `hooks.ts` and `queries.ts` have no React in them and carry the tests.

## Run updates

A run page opens `EventSource` on `/runs/{id}/events` while the run is active and writes each event
into the query cache. If the stream fails, the same query polls every second. The run list and the
header indicator poll `/runs`: every 1.5 s while something is active, else every 15 s.

## Playback

`PlaybackClock` holds the current time and calls its listeners on each animation frame. Listeners
change the DOM directly; React only re-renders when play, pause or speed changes.

- **Diagram**: nodes and edges register their elements with `DiagramAnimator`. Each frame sets a
  transform (stock level), a dash offset and a stroke width (flows). Numbers are written about 12
  times per second.
- **Time charts**: drawn once. A cover with the panel colour moves over the plot. This works because
  the plot margins are fixed (`PLOT` in `charts/options.ts`); change them only there.
- **Phase plots**: the dot moves every frame, the trail is extended when a sample is passed.
- **Reduced motion**: playback does not start by itself, time moves in 28 steps, dashes stand still.

A stock's level is relative to its own range over the run, always including zero. A flow's speed and
width are relative to its own largest absolute value; a negative flow runs backwards.

## Dates

Time stays numeric in state, axes, sliders and addresses; a `Calendar` only changes how it is written.
`calendarOf` takes it from `result.time.dates` and interpolates between them. `calendarFrom` computes
it from `definition.time` where there is no result yet, with the rules of the engine's `dates.py`:
change both together. Components read it with `useCalendar`; the pages set it with `ResultCalendar`
or `CalendarProvider`.

ECharts keeps a value axis. `timeAxis` gives it the numeric positions of round dates as
`customValues`, and `EChart` computes them again after a zoom. Dates are written with English month
names, without the browser's locale, so that 3/4 cannot be misread. All moments are UTC. The time of
day appears when points are less than a day apart.

The comparison shows dates only if all runs have the same ones for the same times, else numbers.

## Measured data

The file goes to the server twice: for the preview and for the import. The import returns the text of
the model, which is saved with `PUT`, or with `POST` as a copy of an example. It returns no points, so
`readPoints` finds them in the text for the chart. That reader knows JSON and the YAML and TOML that
the server writes; for anything else the card shows only the numbers of the summary.

*Save and calibrate* opens `/models/{id}?run=calibrate&data=a,b`. `run` opens any kind of run there.

## Verdicts

- **Forecast**: no verdict below 10 hidden points (`FEW_POINTS`) or when a calibration did not
  converge. A band counts as too narrow or too wide only if so many hits or misses have a chance
  below 2% in a binomial distribution. This takes points as independent, which neighbours are not.
- **Discovery**: a limit with a p-value above 0.05 is marked as possible chance (`DOUBTFUL`).
- **Information**: at most eight options are drawn, the best on average. A constant whose interval
  reaches zero is marked as perhaps worth nothing.

## Array variables

Results contain `pop[north]`, graphs contain `pop`. `matchSeries` in `src/lib/names.ts` resolves a
name to itself, to all elements of a base name, or to the base of an element. In the diagram an array
stock or flow shows the total of its elements. Array auxiliaries show no number, because a total is
not meaningful for quantities such as fractions.

## Diagram layout

Positions in the model file are treated as centres and kept. Otherwise:

1. Stocks and flows form chains, ordered left to right along the material flow.
2. Flows with one open end get a cloud.
3. Other variables settle near what they influence in a small deterministic force simulation.

Outputs of an agent population or process form a block that other variables stay out of; modules,
populations and processes get a dashed frame. In the read-only diagram dragging is temporary. The
editor writes positions to `layout`, whose keys must be ids of variables: moving a module moves all of
its variables.

## Diagram editor

Every operation is a pure function in `model-edit.ts` that takes a definition and returns a new one or
a sentence that says why it is impossible. The history holds these definitions, so undo needs no
inverse operations. Each change is checked with `/models/validate` after a short pause. An influence
drawn to a variable that already has an equation is kept as a missing input until the equation uses it.

Saving sends the changed definition to `/models/patch`, which keeps comments and style of the text,
and then stores the text with `PUT`. For an example it creates a copy. Modules, agents and processes
can be moved and deleted here; their content is edited in the source.

## Live runs and games

`useLive` sends the source with the present constants to `/models/live` after a pause, cancels the
request before it, and keeps the last result on screen. The curve before the last change stays as a
faint line. A model that is too large for this is answered with status 413 (`isTooLarge` in `api.ts`).

A game sends all decisions so far as `decisions` with `time.stop` at the present time, so each turn is
computed from the start and is exact. *Save as a run* sends the same decisions to `/runs`. The choice of charts, numbers and decisions is
kept in the address. Each field of the address goes before the saved dashboard (`?dashboard=name`, else the
first in the model), and that before a choice made from the model (`chooseDashboard`). Saving one writes the
section `dashboards` through `useSaveDefinition`: patch, then `PUT`, or a copy of an example.
The page is keyed by the definition without its dashboards, so that saving one does not end the game.

## Rules

The engine turns a rule into `<rule>_active` and `<constant>_in_force`. The editor has no server answer for
unsaved changes, so `computedVariables` in `rules.ts` writes the same equations; a test holds them against
those of the engine. These nodes are marked `computed`: they can be moved, but not renamed, connected to or
deleted. Results do not list rules. `ruleSpans` recognises a state by the end of its id and of its
label (`: active`).

## Maps

`map-view.tsx` draws SVG and changes attributes in a frame listener, like the other animated parts.
Scales cover all times and scenarios. Colour is one hue (`sequential` in `chart-theme.ts`), its low end near
the surface in both themes. Longitudes are shortened by the cosine of the middle latitude; there are no
tiles and no requests. At most 60 arrows are drawn, the strongest ones. Imported outlines are reduced
with one tolerance (Douglas-Peucker) to at most 1500 points together, so neighbours may show thin gaps.

## Stories

`markdown.ts` returns a tree and `markdown.tsx` makes React elements from it. No HTML is ever set, and
`safeLink` lets only `http`, `https` and `mailto` through. Figures use stored results. Sliders send the source of
the run with all its constants to `/models/live`, so that only the moved ones differ; until one is moved,
the stored result itself is shown. `LeaveGuard` asks before links, the back button (Navigation API, where
the browser has it) and closing the tab.

## Loading on demand

React Flow, ECharts, CodeMirror, KaTeX with its fonts, the editor and the live view are separate
chunks. KaTeX runs with `trust: false`.

## Colours and type

Tokens are CSS variables in `globals.css`, with separate light and dark values. Chart colours are in
`src/lib/chart-theme.ts`. Their order was checked for colour-vision deficiency on both panel colours:
assign them in order and do not add a ninth. The typeface is Archivo, self-hosted through
`next/font`; builds need no network access for fonts.
