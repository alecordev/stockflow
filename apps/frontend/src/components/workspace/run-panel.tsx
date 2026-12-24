"use client";

import { Play } from "lucide-react";
import { useMemo, useState } from "react";
import type {
  CalibrationSpec,
  Definition,
  DiscoverySpec,
  ForecastSpec,
  InformationSpec,
  ModelDetail,
  OptimizationSpec,
  PolicySpec,
  RunKind,
  RunRequest,
  SensitivitySpec,
} from "@/lib/api";
import { readTime, type Constant, type Scenario } from "@/lib/definition";
import { plural } from "@/lib/format";
import { useCreateRun } from "@/lib/queries";
import { commonRequest, simulationRequest, type RunIntent, type RunSettings } from "@/lib/run-settings";
import { Button } from "../ui/button";
import { ErrorNotice } from "../ui/feedback";
import { Segmented } from "../ui/segmented";
import { CalibrationSetup } from "./calibration-setup";
import { ConstantSliders } from "./constant-sliders";
import { DiscoverySetup } from "./discovery-setup";
import { ForecastSetup } from "./forecast-setup";
import { InformationSetup } from "./information-setup";
import { OptimizationSetup } from "./optimization-setup";
import { PolicySetup } from "./policy-setup";
import { RecentRuns } from "./recent-runs";
import { ScenarioPicker } from "./scenario-picker";
import { SensitivitySetup } from "./sensitivity-setup";
import { TestList } from "./test-list";
import { TimeSettingsForm } from "./time-settings-form";

const KINDS: { value: RunKind; label: string }[] = [
  { value: "simulate", label: "Simulate" },
  { value: "sensitivity", label: "Sensitivity" },
  { value: "optimize", label: "Optimize" },
  { value: "calibrate", label: "Calibrate" },
  { value: "policy", label: "Policies" },
  { value: "test", label: "Test" },
  { value: "forecast", label: "Forecast" },
  { value: "discover", label: "Discover" },
  { value: "information", label: "Information" },
];
const ACTIONS: Record<RunKind, string> = {
  simulate: "Run simulation",
  sensitivity: "Run sensitivity analysis",
  optimize: "Run optimization",
  calibrate: "Run calibration",
  policy: "Search policies",
  test: "Run tests",
  forecast: "Check forecasts",
  discover: "Find the conditions",
  information: "Value information",
};

/** Either a definition stored in the model, one made in the form, or the reason why there is none. */
export type Choice<T> = { value: string | T; problem: null } | { value: null; problem: string };
export type SetupProps<T> = {
  modelId: string;
  definition: Definition;
  constants: readonly Constant[];
  onChange: (choice: Choice<T>) => void;
};
type Choices = {
  sensitivity?: Choice<SensitivitySpec>;
  optimization?: Choice<OptimizationSpec>;
  calibration?: Choice<CalibrationSpec>;
  policy?: Choice<PolicySpec>;
  forecast?: Choice<ForecastSpec>;
  discovery?: Choice<DiscoverySpec>;
  information?: Choice<InformationSpec>;
};
const FIELD: Partial<Record<RunKind, keyof Choices>> = {
  sensitivity: "sensitivity",
  optimize: "optimization",
  calibrate: "calibration",
  policy: "policy",
  forecast: "forecast",
  discover: "discovery",
  information: "information",
};

export function RunPanel({
  model,
  constants,
  scenarios,
  settings,
  onSettings,
  unsaved,
  onOpen,
  intent,
}: {
  model: ModelDetail;
  constants: readonly Constant[];
  scenarios: readonly Scenario[];
  settings: RunSettings;
  onSettings: (settings: RunSettings) => void;
  unsaved: boolean;
  /** Shows a page, or offers it while something is not saved. */
  onOpen: (href: string, what: string) => void;
  /** Kind of run to start with, for links from other pages. */
  intent?: RunIntent | null;
}) {
  const create = useCreateRun();
  const time = useMemo(() => readTime(model.definition), [model.definition]);
  const [kind, setKind] = useState<RunKind>(intent?.kind ?? "simulate");
  // Forms are mounted on first use and then kept, so that a definition survives a look elsewhere.
  const [opened, setOpened] = useState<ReadonlySet<RunKind>>(new Set(intent ? [intent.kind] : []));
  const [choices, setChoices] = useState<Choices>({});
  const report = useMemo(() => {
    const into = <K extends keyof Choices>(field: K) => (choice: Choices[K]) =>
      setChoices((current) => ({ ...current, [field]: choice }));
    return {
      sensitivity: into("sensitivity"),
      optimization: into("optimization"),
      calibration: into("calibration"),
      policy: into("policy"),
      forecast: into("forecast"),
      discovery: into("discovery"),
      information: into("information"),
    };
  }, []);

  const field = FIELD[kind];
  const choice = field ? choices[field] : undefined;
  const blocked = field !== undefined && !choice?.value;
  const changed = Object.keys(settings.overrides).length;

  const run = () => {
    const request: RunRequest =
      kind === "simulate"
        ? simulationRequest(model.id, settings, scenarios)
        : {
            model_id: model.id,
            kind,
            ...(typeof choice?.value === "string" ? { name: choice.value } : {}),
            ...commonRequest(settings),
            ...(field && choice?.value ? { [field]: choice.value } : {}),
          };
    create.mutate(request, { onSuccess: (created) => onOpen(`/runs/${encodeURIComponent(created.id)}`, "The run has started.") });
  };
  const setup = { modelId: model.id, definition: model.definition, constants };

  return (
    <>
      <div className="border-b border-line p-3">
        <Segmented
          label="Kind of run"
          columns={3}
          options={KINDS}
          value={kind}
          onChange={(next) => {
            setKind(next);
            setOpened((current) => new Set([...current, next]));
            create.reset();
          }}
        />
      </div>
      <div className="flex min-h-0 flex-1 flex-col divide-y divide-line overflow-y-auto">
        {kind === "simulate" && scenarios.length > 1 && (
          <ScenarioPicker scenarios={scenarios} chosen={settings.scenarios} onChange={(names) => onSettings({ ...settings, scenarios: names })} />
        )}
        {opened.has("sensitivity") && (
          <div hidden={kind !== "sensitivity"}>
            <SensitivitySetup {...setup} onChange={report.sensitivity} />
          </div>
        )}
        {opened.has("optimize") && (
          <div hidden={kind !== "optimize"}>
            <OptimizationSetup {...setup} onChange={report.optimization} />
          </div>
        )}
        {opened.has("calibrate") && (
          <div hidden={kind !== "calibrate"}>
            <CalibrationSetup {...setup} measured={intent?.measured} onChange={report.calibration} />
          </div>
        )}
        {opened.has("policy") && (
          <div hidden={kind !== "policy"}>
            <PolicySetup {...setup} onChange={report.policy} />
          </div>
        )}
        {opened.has("forecast") && (
          <div hidden={kind !== "forecast"}>
            <ForecastSetup {...setup} onChange={report.forecast} />
          </div>
        )}
        {opened.has("discover") && (
          <div hidden={kind !== "discover"}>
            <DiscoverySetup {...setup} onChange={report.discovery} />
          </div>
        )}
        {opened.has("information") && (
          <div hidden={kind !== "information"}>
            <InformationSetup {...setup} scenarios={scenarios} onChange={report.information} />
          </div>
        )}
        {kind === "test" && <TestList definition={model.definition} />}
        <ConstantSliders
          constants={constants}
          overrides={settings.overrides}
          onChange={(overrides) => onSettings({ ...settings, overrides })}
        />
        <TimeSettingsForm
          time={time}
          overrides={settings.time}
          onChange={(next) => onSettings({ ...settings, time: next })}
          seed={settings.seed}
          onSeed={(seed) => onSettings({ ...settings, seed })}
        />
        <RecentRuns modelId={model.id} />
      </div>
      <div className="flex flex-col gap-2 border-t border-line bg-panel p-3 max-lg:sticky max-lg:bottom-0 max-lg:z-20">
        {unsaved && <p className="text-sm text-warn">Unsaved source changes are not part of the run.</p>}
        {create.isError && <ErrorNotice title="The run was not started" error={create.error} />}
        {blocked && choice?.problem && <p className="text-sm text-muted">{choice.problem}</p>}
        <Button variant="primary" className="w-full" disabled={blocked || create.isPending} onClick={run}>
          <Play aria-hidden className="size-4" />
          {create.isPending ? "Starting" : ACTIONS[kind]}
        </Button>
        {changed > 0 && <p className="text-center text-sm text-muted">With {plural(changed, "changed constant")}</p>}
      </div>
    </>
  );
}
