"use client";

import { ArrowRight, Link2, RotateCcw, Save, Settings2, Undo2 } from "lucide-react";
import dynamic from "next/dynamic";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { isTooLarge, type ModelDetail } from "@/lib/api";
import { readConstants, readTime, type Constant } from "@/lib/definition";
import { calendarFrom, timeText } from "@/lib/dates";
import { formatNumber } from "@/lib/format";
import {
  advance,
  chooseDashboard,
  decisionsAt,
  defaultDecisions,
  defaultEvery,
  fitEvery,
  gameRequest,
  gameRun,
  readDashboard,
  readDashboards,
  sameDashboard,
  startGame,
  stepBack,
  writeDashboard,
  type Dashboard,
} from "@/lib/game";
import { humanize } from "@/lib/names";
import { useCreateRun, useLive, useGraph } from "@/lib/queries";
import { asList, asRecord, asText } from "@/lib/references";
import { CalendarProvider } from "../charts/calendar";
import { Button, ButtonLink } from "../ui/button";
import { ErrorNotice, Loading, Notice } from "../ui/feedback";
import { Field, NumberInput, Select } from "../ui/field";
import { MultiPicker } from "../ui/multi-picker";
import { ConstantSliders } from "../workspace/constant-sliders";
import { WithModel } from "../workspace/with-model";
import { SavedDashboards } from "./saved-dashboards";

const Board = dynamic(() => import("./board").then((module) => module.Board), {
  ssr: false,
  loading: () => <Loading what="dashboard" />,
});

export function GamePage({ id }: { id: string }) {
  return (
    <WithModel id={id}>
      {(model) => {
        // Another version of the model is another game, but a saved dashboard does not end the present one.
        const { dashboards: _dashboards, ...rules } = model.definition;
        return <Play key={JSON.stringify(rules)} model={model} />;
      }}
    </WithModel>
  );
}

/** Constants that can change during a run: those without dimensions. */
const decidable = (constants: readonly Constant[]) => constants.filter((constant) => !constant.id.includes("["));

function Play({ model }: { model: ModelDetail }) {
  const router = useRouter();
  const query = useSearchParams();
  const { definition } = model;
  const time = useMemo(() => readTime(definition), [definition]);
  const calendar = useMemo(() => calendarFrom(time), [time]);
  const constants = useMemo(() => decidable(readConstants(definition)), [definition]);
  const dashboards = useMemo(() => readDashboards(definition), [definition]);
  const named = query.get("dashboard");
  const saved = dashboards.find((item) => item.name === named) ?? dashboards[0] ?? null;
  const board = useMemo<Dashboard>(() => {
    const stocks = Object.keys(asRecord(definition.stocks)).slice(0, 4);
    return chooseDashboard(readDashboard(new URLSearchParams(query)), saved, () => ({
      charts: stocks,
      numbers: stocks,
      decisions: defaultDecisions(definition, constants.map((constant) => constant.id)),
    }));
  }, [query, definition, constants, saved]);
  const every = board.every === null ? defaultEvery(definition) : fitEvery(definition, board.every);
  const [game, setGame] = useState(() => startGame(definition, every));
  const [draft, setDraft] = useState<Record<string, number>>({});
  const [setup, setSetup] = useState(false);
  const request = useMemo(() => gameRequest(definition, game, model), [definition, game, model]);
  const live = useLive(request);
  const save = useCreateRun();

  useEffect(() => {
    document.title = `Play ${model.title}, Stockflow`;
  }, [model.title]);

  const show = (address: string) => router.replace(`/models/${encodeURIComponent(model.id)}/play${address && `?${address}`}`, { scroll: false });
  const nameOf = (name: string | null | undefined) => (name ? `dashboard=${encodeURIComponent(name)}` : "");
  const change = (next: Partial<Dashboard>) =>
    show([nameOf(saved?.name), writeDashboard({ ...board, ...next })].filter(Boolean).join("&"));
  const restart = (length = every) => {
    setGame(startGame(definition, length));
    setDraft({});
  };
  const inForce = decisionsAt(game, game.now);
  const decisions = constants.filter((constant) => board.decisions.includes(constant.id));
  const begun = game.now > game.start;
  const over = game.now >= game.stop;
  const waiting = live.isFetching;
  const length = Math.min(every, game.stop - game.now);

  return (
    <div className="flex flex-1 flex-col">
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line bg-panel px-4 py-3 sm:px-6">
        <div className="mr-auto min-w-0">
          <h1 className="text-xl">{model.title}</h1>
          <p className="text-sm text-muted">Decide, advance, and see what happens.</p>
        </div>
        {dashboards.length > 1 && saved && (
          <Select aria-label="Saved dashboard" className="!h-10 !w-auto max-w-60" value={saved.name} onChange={(event) => show(nameOf(event.target.value))}>
            {dashboards.map((item) => (
              <option key={item.name} value={item.name}>
                {item.title}
              </option>
            ))}
          </Select>
        )}
        <Button aria-expanded={setup} onClick={() => setSetup(!setup)}>
          <Settings2 aria-hidden className="size-4" /> Dashboard
        </Button>
        <ButtonLink href={`/models/${encodeURIComponent(model.id)}`}>Open model</ButtonLink>
      </header>
      {setup && (
        <DashboardSetup
          model={model}
          board={{ ...board, every }}
          constants={constants}
          locked={begun}
          onChange={(next) => {
            change(next);
            if (next.every) restart(fitEvery(definition, next.every));
          }}
        >
          <SavedDashboards
            model={model}
            board={board}
            current={saved}
            changed={saved !== null && !sameDashboard(board, saved)}
            onOpen={(name) => show(nameOf(name))}
          />
        </DashboardSetup>
      )}
      <div className="grid flex-1 grid-cols-[minmax(0,1fr)] gap-5 px-4 py-5 sm:px-6 lg:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="min-w-0">
          {live.isError ? (
            <Failure error={live.error} modelId={model.id} onBack={begun ? () => setGame(stepBack(game)) : null} />
          ) : live.data ? (
            <CalendarProvider calendar={calendar}>
              <Board result={live.data.result} game={game} charts={board.charts} numbers={board.numbers} />
            </CalendarProvider>
          ) : (
            <Loading what="first state" />
          )}
        </div>
        <aside aria-label="Decisions" className="flex flex-col self-start rounded-lg border border-line bg-panel lg:sticky lg:top-4 lg:max-h-[calc(100dvh-2rem)]">
          <div className="border-b border-line p-4" role="status">
            <p className="text-sm text-muted">Now</p>
            <p className="text-3xl font-bold">
              {formatNumber(game.now)} <span className="text-base font-normal text-muted">of {formatNumber(game.stop)} {time.unit}</span>
            </p>
            {calendar && (
              <p className="text-sm">
                {timeText(game.now, "", calendar)} <span className="text-muted">to {timeText(game.stop, "", calendar)}</span>
              </p>
            )}
            <span aria-hidden className="mt-2 block h-2 overflow-hidden rounded-full bg-sunken">
              <span
                className="block h-full origin-left bg-water transition-transform duration-300 motion-reduce:transition-none"
                style={{ transform: `scaleX(${(game.now - game.start) / (game.stop - game.start || 1)})` }}
              />
            </span>
          </div>
          <div className="min-h-0 overflow-y-auto">
            {decisions.length === 0 ? (
              <p className="p-4 text-sm text-muted">Choose under Dashboard which constants can be decided.</p>
            ) : (
              <ConstantSliders
                title="Your decisions"
                constants={decisions.map((constant) => ({ ...constant, value: inForce[constant.id] ?? constant.value }))}
                overrides={draft}
                onChange={setDraft}
              />
            )}
          </div>
          <div className="flex flex-col gap-2 border-t border-line p-4">
            {over ? (
              <Button variant="primary" onClick={() => restart()}>
                <RotateCcw aria-hidden className="size-4" /> Play again
              </Button>
            ) : (
              <Button
                variant="primary"
                disabled={waiting || live.isError}
                onClick={() => {
                  setGame(advance({ ...game, every }, { ...originals(decisions), ...inForce, ...draft }));
                  setDraft({});
                }}
              >
                Advance {formatNumber(length)} {time.unit} <ArrowRight aria-hidden className="size-4" />
              </Button>
            )}
            {begun && (
              <div className="flex gap-2">
                <Button size="sm" className="flex-1" disabled={waiting} onClick={() => setGame(stepBack(game))}>
                  <Undo2 aria-hidden className="size-4" /> One turn back
                </Button>
                {!over && (
                  <Button size="sm" className="flex-1" onClick={() => restart()}>
                    <RotateCcw aria-hidden className="size-4" /> Start over
                  </Button>
                )}
              </div>
            )}
            {begun && (
              <Button
                size="sm"
                disabled={waiting || live.isError || save.isPending}
                onClick={() =>
                  save.mutate(gameRun(model.id, game), { onSuccess: (run) => router.push(`/runs/${encodeURIComponent(run.id)}`) })
                }
              >
                <Save aria-hidden className="size-4" /> {save.isPending ? "Saving" : "Save as a run"}
              </Button>
            )}
            {save.isError && <ErrorNotice title="The game was not saved" error={save.error} />}
          </div>
        </aside>
      </div>
    </div>
  );
}

const originals = (constants: readonly Constant[]) => Object.fromEntries(constants.map(({ id, value }) => [id, value]));

function Failure({ error, modelId, onBack }: { error: unknown; modelId: string; onBack: (() => void) | null }) {
  const tooLarge = isTooLarge(error);
  const actions = (
    <div className="mt-3 flex gap-2">
      {onBack && (
        <Button size="sm" onClick={onBack}>
          Take the last turn back
        </Button>
      )}
      <ButtonLink size="sm" href={`/models/${encodeURIComponent(modelId)}`}>
        Open model
      </ButtonLink>
    </div>
  );
  if (!tooLarge) {
    return (
      <ErrorNotice title="The simulation stopped" error={error}>
        {actions}
      </ErrorNotice>
    );
  }
  return (
    <Notice tone="info">
      <p className="font-semibold">This model cannot be played</p>
      <p>It is too large to compute a turn at once. Start a normal run on its page.</p>
      {actions}
    </Notice>
  );
}

function DashboardSetup({
  model,
  board,
  constants,
  locked,
  onChange,
  children,
}: {
  model: ModelDetail;
  board: Dashboard;
  constants: readonly Constant[];
  locked: boolean;
  onChange: (change: Partial<Dashboard>) => void;
  children: React.ReactNode;
}) {
  const graph = useGraph(model.id);
  const [copied, setCopied] = useState(false);
  const variables = (graph.data?.nodes ?? []).filter((node) => !["constant", "lookup"].includes(node.kind));
  // A saved dashboard names a chart of the model by its place in the list.
  const charts = asList(model.definition.charts).map((raw, index) => {
    const { title, y } = asRecord(raw);
    return { id: String(index), label: asText(title) || asList(y).map((name) => humanize(String(name))).join(", "), detail: "chart of the model" };
  });
  return (
    <section aria-label="Dashboard" className="border-b border-line bg-panel px-4 py-5 sm:px-6">
      <div className="grid gap-6 md:grid-cols-3">
        <MultiPicker label="Charts" options={[...charts, ...variables]} value={board.charts} onChange={(charts) => onChange({ charts: [...charts] })} />
        <MultiPicker label="Large numbers" options={variables} value={board.numbers} onChange={(numbers) => onChange({ numbers: [...numbers] })} />
        <MultiPicker
          label="Decisions"
          options={constants}
          value={board.decisions}
          onChange={(decisions) => onChange({ decisions: [...decisions] })}
        />
      </div>
      <div className="mt-5 flex flex-wrap items-end gap-4">
        <div className="w-44">
          <Field label="Length of a turn" hint={locked ? "A change starts the game over." : undefined}>
            <NumberInput value={board.every ?? undefined} onChange={(every) => every !== undefined && every > 0 && onChange({ every })} />
          </Field>
        </div>
        <Button
          onClick={() =>
            void navigator.clipboard.writeText(window.location.href).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 2000);
            })
          }
        >
          <Link2 aria-hidden className="size-4" /> {copied ? "Copied" : "Copy link to this dashboard"}
        </Button>
        {children}
      </div>
    </section>
  );
}
