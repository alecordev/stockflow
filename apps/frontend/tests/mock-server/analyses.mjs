/** Results of every kind of run, in the shapes of the contract. Cheap imitations of the real methods. */
import { datesOf, timeOf } from "./dates.mjs";
import { discover, forecast, information } from "./futures.mjs";
import { parse, namesIn, simulate } from "./engine.mjs";

const id = (name) => String(name).replaceAll(".", "_");
const quantile = (sorted, share) => sorted[Math.round(share * (sorted.length - 1))];
const mean = (values) => values.reduce((sum, value) => sum + value, 0) / values.length;
const ascending = (values) => values.filter((value) => value !== null).sort((a, b) => a - b);
/** Evenly spread numbers in 0..1, different for each dimension and the same on every call. */
export const spread = (index, dimension) => ((index + 1) * [0.618034, 0.754878, 0.569841, 0.819173][dimension % 4]) % 1;

function stats(values) {
  const sorted = ascending([...values]);
  return { initial: values[0], final: values.at(-1), min: sorted[0], max: sorted.at(-1), mean: mean(sorted) };
}
export const reduce = (values, how, step) =>
  ({ final: values.at(-1), mean: mean(values), min: Math.min(...values), max: Math.max(...values), integral: mean(values) * step })[how ?? "final"];

/** A draw from a distribution of the model format. */
export function draw({ distribution = "uniform", min, max, mean: centre, sd, mode }, u, v) {
  if (distribution === "uniform") return min + (max - min) * u;
  if (distribution === "triangular") {
    const cut = (mode - min) / (max - min);
    return u < cut ? min + Math.sqrt(u * (max - min) * (mode - min)) : max - Math.sqrt((1 - u) * (max - min) * (max - mode));
  }
  const normal = centre + sd * Math.sqrt(-2 * Math.log(u || 1e-9)) * Math.cos(2 * Math.PI * v);
  if (distribution === "lognormal") return Math.exp(normal);
  return Math.min(max ?? Infinity, Math.max(min ?? -Infinity, normal));
}

export function bandOf(runs) {
  const at = (share) => runs[0].map((_, index) => {
    const sorted = ascending(runs.map((values) => values[index]));
    return share === null ? mean(sorted) : quantile(sorted, share);
  });
  return { p05: at(0.05), p25: at(0.25), p50: at(0.5), p75: at(0.75), p95: at(0.95), mean: at(null) };
}

export function resultsOf(model, request) {
  const { definition, kinds } = model;
  const time = { ...model.time, ...request.time };
  const constants = Object.fromEntries([...model.nodes].filter(([, node]) => node.kind === "constant").map(([name, node]) => [name, node.value]));
  const overrides = request.overrides ?? {};
  const spec = (value, section) => (typeof value === "string" ? definition[section][value] : value);
  const run = (changes = {}) => simulate(model, { ...overrides, ...changes, ...request.decisions }, time).series;
  const dataset = (name, title, changes = {}) => {
    const series = run(changes);
    return {
      name, title, parameters: { ...constants, ...overrides, ...changes }, series,
      summary: Object.fromEntries(Object.entries(series).map(([key, values]) => [key, stats(values)])),
    };
  };
  const known = [...kinds].map(([key, { kind, item }]) => ({ id: key, kind, unit: item.unit ?? "", label: item.label || key.replaceAll("_", " "), doc: item.doc ?? "" }));
  const base = {
    kind: request.kind,
    model: { name: definition.name, title: definition.title ?? "", description: definition.description ?? "" },
    time: { unit: time.unit, values: simulate(model, {}, time).times },
    variables: known.filter((variable) => variable.kind !== "constant"), // like the API: only what was computed
    maps: mapsOf(definition, kinds),
    charts: (definition.charts ?? []).map((chart, index) => ({
      kind: "line", ...chart, x: chart.x ? id(chart.x) : "time", y: chart.y.map(id), id: `chart-${index + 1}`,
    })),
  };
  const about = (name) => known.find((variable) => variable.id === name);
  const future = { definition, run, times: base.time.values, span: time.stop - time.start, labelOf: (name) => about(name)?.label ?? name, unitOf: (name) => about(name)?.unit ?? "" };
  const kindsOfRun = {
    simulate() {
      const scenarios = request.scenarios ?? ["base"];
      const datasets = scenarios.map((name) => {
        const scenario = definition.scenarios?.[name];
        return { ...dataset(name, scenario?.title ?? (name === "base" ? "Base" : name), scenario?.set) };
      });
      return { datasets: Object.keys(overrides).length > 0 ? [...datasets, dataset("custom", "Custom")] : datasets };
    },
    sensitivity: () => sensitivity(spec(request.sensitivity, "sensitivity"), run),
    optimize: () => optimize(spec(request.optimization, "optimization"), dataset, time),
    calibrate: () => calibrate(spec(request.calibration, "calibration"), definition, dataset, base.time.values, constants, run),
    policy: () => policy(spec(request.policy, "policies"), dataset, run, time),
    test: () => tests(definition, run, base.time.values),
    forecast: () => forecast(spec(request.forecast, "forecasts"), future),
    discover: () => discover(spec(request.discovery, "discovery"), future),
    information: () => information(spec(request.information, "information"), future),
  };
  base.time.dates = datesOf(definition.time ?? {}, base.time.values);
  return { ...base, ...kindsOfRun[request.kind]() };
}

function mapsOf(definition, kinds) {
  const unit = (name) => kinds.get(name)?.item.unit ?? "";
  return Object.entries(definition.maps ?? {}).map(([name, map]) => ({
    id: name, title: map.title || name.replaceAll("_", " "), dimension: map.dimension, coordinates: map.coordinates ?? "geographic",
    places: definition.dimensions[map.dimension].map((place) => ({
      name: place, label: place.replaceAll("_", " "), x: map.places[place][0], y: map.places[place][1], shape: map.shapes?.[place] ?? [],
      color: `${id(map.color)}[${place}]`, size: map.size ? `${id(map.size)}[${place}]` : null,
    })),
    color: id(map.color), size: map.size ? id(map.size) : null, unit: unit(id(map.color)),
    flows: map.flows ? kinds.get(id(map.flows)).item.dims.map((dim) => definition.dimensions[dim]).reduce((from, to) => from.flatMap((a) => to.map((b) => ({ from: a, to: b, variable: `${id(map.flows)}[${a},${b}]` })))) : [],
    flow_unit: map.flows ? unit(id(map.flows)) : "",
  }));
}

function sensitivity(wanted, run) {
  const { runs = 200, parameters, outputs = [], method } = wanted;
  const count = Math.min(runs, 200);
  const samples = Object.fromEntries(Object.keys(parameters).map((name) => [name, []]));
  const all = Array.from({ length: count }, (_, index) => {
    const values = Object.fromEntries(Object.entries(parameters).map(([name, item], at) => [name, draw(item, spread(index, at), spread(index, at + 1))]));
    for (const [name, value] of Object.entries(values)) samples[name].push(value);
    return run(values);
  });
  const finals = Object.fromEntries(outputs.map((name) => [name, all.map((series) => series[name].at(-1))]));
  const influence = Object.fromEntries(outputs.map((name) => [name, Object.fromEntries(Object.entries(samples).map(([key, values]) => [key, rankCorrelation(values, finals[name])]))]));
  const shares = (output) => {
    const squares = Object.entries(influence[output]).map(([name, value]) => [name, value ** 2 + 0.05]);
    const total = squares.reduce((sum, [, value]) => sum + value, 0);
    return Object.fromEntries(squares.map(([name, value]) => {
      const first = (0.8 * value) / total;
      const all = first + 0.1;
      return [name, { first, first_low: first - 0.07, first_high: first + 0.07, total: all, total_low: all - 0.05, total_high: all + 0.05 }];
    }));
  };
  return {
    runs, failed_runs: 0, bands: Object.fromEntries(outputs.map((name) => [name, bandOf(all.map((series) => series[name]))])),
    samples: { parameters: samples, finals }, influence,
    sobol: method === "sobol" ? Object.fromEntries(outputs.map((name) => [name, shares(name)])) : null,
  };
}

function rankCorrelation(a, b) {
  const ranks = (values) => {
    const result = [];
    values.map((value, index) => [value, index]).sort((x, y) => x[0] - y[0]).forEach(([, index], rank) => (result[index] = rank));
    return result;
  };
  const [x, y] = [ranks(a), ranks(b)];
  return 1 - (6 * x.reduce((sum, rank, index) => sum + (rank - y[index]) ** 2, 0)) / (a.length * (a.length ** 2 - 1));
}

function optimize(wanted, dataset, time) {
  const names = Object.entries(wanted.parameters);
  const sign = wanted.goal === "maximize" ? 1 : -1;
  const score = ({ series }) => {
    if (wanted.goal !== "fit") return reduce(series[wanted.variable], wanted.reduce, time.stop - time.start);
    return Math.sqrt(mean(series[wanted.variable].map((value, index) => (value - series[wanted.data][index]) ** 2)));
  };
  const baseline = dataset("base", "Base");
  let best = null;
  const history = Array.from({ length: 40 }, (_, index) => {
    const parameters = Object.fromEntries(names.map(([name, [low, high]], at) => [name, low + (high - low) * spread(index, at)]));
    const value = score(dataset("trial", "", parameters));
    if (!best || sign * value > sign * best.value) best = { value, parameters };
    return { evaluation: index + 1, value, best: best.value };
  });
  return { goal: wanted.goal, variable: wanted.variable, best, baseline: score(baseline), evaluations: 40, history, datasets: [baseline, dataset("optimized", "Optimized", best.parameters)] };
}

function calibrate(wanted, definition, dataset, times, constants, run) {
  const nearest = (time) => times.reduce((best, value, index) => (Math.abs(value - time) < Math.abs(times[best] - time) ? index : best), 0);
  const error = (series) => mean(wanted.observations.flatMap(({ variable, data }) => {
    const { times: at, values } = definition.data[data];
    return at.map((time, index) => (series[variable][nearest(timeOf(time, definition.time ?? {}))] - values[index]) ** 2);
  }));
  const names = Object.entries(wanted.parameters);
  const trials = Array.from({ length: 300 }, (_, index) => {
    const parameters = Object.fromEntries(names.map(([name, item], at) => [name, draw(item, spread(index, at), spread(index, at + 1))]));
    const series = run(parameters);
    return { parameters, series, error: error(series) };
  }).sort((a, b) => a.error - b.error);
  // Importance resampling: good trials appear often, each with a little noise.
  const scale = trials[0].error || 1;
  const kept = trials.slice(0, 40);
  const samples = Object.fromEntries(names.map(([name]) => {
    const width = (Math.max(...kept.map((trial) => trial.parameters[name])) - Math.min(...kept.map((trial) => trial.parameters[name]))) / 12;
    return [name, kept.flatMap((trial, index) => Array.from({ length: Math.max(1, Math.round(60 * Math.exp(-trial.error / scale / 6))) }, (_, copy) => trial.parameters[name] + width * (spread(index * 60 + copy, 1) + spread(index * 60 + copy, 2) - 1)))];
  }));
  // Few samples do not settle: that is how the page's warning can be seen.
  const converged = (wanted.samples ?? 4000) >= 1000;
  const parameters = Object.fromEntries(names.map(([name], at) => {
    const sorted = ascending([...samples[name]]);
    const middle = mean(sorted);
    return [name, {
      mean: middle, sd: Math.sqrt(mean(sorted.map((value) => (value - middle) ** 2))), p05: quantile(sorted, 0.05), p50: quantile(sorted, 0.5), p95: quantile(sorted, 0.95),
      best: trials[0].parameters[name], before: constants[name], rhat: converged ? 1.01 : 1.2 + at / 10, ess: converged ? 850 : 40,
    }];
  }));
  return {
    evaluations: wanted.samples ?? 4000, acceptance: 0.28, parameters, converged, samples,
    observations: wanted.observations.map(({ variable, data }) => ({
      variable, data, points: definition.data[data].times.map((time, index) => [timeOf(time, definition.time ?? {}), definition.data[data].values[index]]),
    })),
    bands: Object.fromEntries(wanted.observations.map(({ variable }) => [variable, bandOf(kept.map((trial) => trial.series[variable]))])),
    datasets: [dataset("base", "Base"), dataset("best", "Best fit", trials[0].parameters)],
  };
}

function policy(wanted, dataset, run, time) {
  const objectives = wanted.objectives.map((item) => ({ label: "", reduce: "final", ...item }));
  const score = (series) => objectives.map(({ variable, reduce: how }) => reduce(series[variable], how, time.stop - time.start));
  const signs = objectives.map(({ goal }) => (goal === "maximize" ? 1 : -1));
  const allowed = (series) => (wanted.constraints ?? []).every(({ variable, reduce: how, min = -Infinity, max = Infinity }) => {
    const value = reduce(series[variable], how, time.stop - time.start);
    return value >= min && value <= max;
  });
  const trials = Array.from({ length: 150 }, (_, index) => {
    const parameters = Object.fromEntries(Object.entries(wanted.parameters).map(([name, [low, high]], at) => [name, low + (high - low) * spread(index, at)]));
    const series = run(parameters);
    return { parameters, objectives: score(series), feasible: allowed(series) };
  });
  const feasible = trials.some((trial) => trial.feasible);
  const candidates = trials.filter((trial) => trial.feasible || !feasible);
  const beats = (a, b) => signs.every((sign, at) => sign * a[at] >= sign * b[at]) && signs.some((sign, at) => sign * a[at] > sign * b[at]);
  const front = candidates
    .filter((trial) => !candidates.some((other) => beats(other.objectives, trial.objectives)))
    .map(({ parameters, objectives: values }) => ({ parameters, objectives: values }))
    .sort((a, b) => a.objectives[0] - b.objectives[0]);
  const balanced = Math.floor(front.length / 2);
  const baseline = dataset("base", "Base");
  return {
    evaluations: trials.length, futures: wanted.uncertain ? (wanted.futures ?? 50) : 1, measure: wanted.measure ?? "mean", objectives,
    baseline: score(baseline.series), front, feasible, balanced,
    datasets: [baseline, dataset("balanced", "Balanced", front[balanced].parameters)],
  };
}

function tests(definition, run, times) {
  const compare = { ">=": (a, b) => a >= b, ">": (a, b) => a > b, "<=": (a, b) => a <= b, "<": (a, b) => a < b };
  const outcomes = Object.entries(definition.tests ?? {}).map(([name, raw]) => {
    const item = typeof raw === "string" ? { check: raw } : raw;
    const [operator, left, right] = parse(item.check);
    const [variable] = namesIn(left);
    const limit = right?.[1] ?? 0;
    const values = run(item.set)[variable];
    const failed = values.findIndex((value) => !(compare[operator] ?? (() => true))(value, limit));
    return {
      name, title: item.title || name.replaceAll("_", " "), automatic: false, passed: failed === -1,
      message: failed === -1 ? `${item.check} holds at every time` : `${item.check} is false: ${variable} is ${values[failed].toPrecision(4)}`,
      time: failed === -1 ? null : times[failed],
    };
  });
  outcomes.push({ name: "smaller_step", title: "Half the step gives the same result", automatic: true, passed: true, message: "Largest difference 0.02%", time: null });
  const failed = outcomes.filter((item) => !item.passed).length;
  return { passed: outcomes.length - failed, failed, tests: outcomes };
}
