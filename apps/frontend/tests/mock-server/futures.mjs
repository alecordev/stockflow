/** Results of forecast checks, discovery and the value of information; cheap imitations again. */
import { bandOf, draw, reduce, spread } from "./analyses.mjs";
import { timeOf } from "./dates.mjs";

const mean = (values) => values.reduce((sum, value) => sum + value, 0) / values.length;
const quantile = (values, share) => [...values].sort((a, b) => a - b)[Math.round(share * (values.length - 1))];
const nearest = (times, at) => times.reduce((best, value, index) => (Math.abs(value - at) < Math.abs(times[best] - at) ? index : best), 0);
const sampled = (parameters, index) =>
  Object.fromEntries(Object.entries(parameters).map(([name, item], at) => [name, draw(item, spread(index, at), spread(index, at + 1))]));

export function forecast(wanted, { definition, run, times }) {
  const calibration = definition.calibration[wanted.calibration];
  const trials = Array.from({ length: 200 }, (_, index) => {
    const parameters = sampled(calibration.parameters, index);
    return { parameters, series: run(parameters) };
  });
  const measured = calibration.observations.map(({ variable, data }) => ({
    variable, data,
    points: definition.data[data].times.map((time, index) => ({ time: timeOf(time, definition.time ?? {}), value: definition.data[data].values[index] })),
  }));
  const checks = wanted.cutoffs.map((cutoff) => {
    const from = timeOf(cutoff, definition.time ?? {});
    const to = Math.min(times.at(-1), from + (wanted.horizon ?? Infinity));
    const error = ({ series }) => measured.reduce((sum, { variable, points }) => sum + points.filter((point) => point.time <= from).reduce((all, { time, value }) => all + (series[variable][nearest(times, time)] - value) ** 2, 0), 0);
    const kept = trials.map((trial) => ({ ...trial, error: error(trial) })).sort((a, b) => a.error - b.error).slice(0, 25);
    return {
      from, to, converged: (calibration.samples ?? 4000) >= 1000,
      parameters: Object.fromEntries(Object.keys(calibration.parameters).map((name) => {
        const values = kept.map((trial) => trial.parameters[name]);
        return [name, { p05: quantile(values, 0.05), p50: quantile(values, 0.5), p95: quantile(values, 0.95) }];
      })),
      forecasts: measured.map(({ variable, data, points }) => {
        const noise = quantile(points.map((point) => Math.abs(point.value)), 0.5) * 0.12;
        const bands = Object.fromEntries(Object.entries(bandOf(kept.map((trial) => trial.series[variable]))).map(([name, values]) => {
          const shift = { p05: -1.64, p25: -0.67, p75: 0.67, p95: 1.64 }[name] ?? 0;
          return [name, values.map((value) => value + shift * noise)];
        }));
        const marked = points.map((point) => ({ ...point, seen: point.time <= from }));
        return { variable, data, bands, points: marked, score: score(marked.filter((point) => !point.seen && point.time <= to), marked.filter((point) => point.seen).at(-1), bands, times) };
      }),
    };
  });
  const scores = measured.flatMap(({ variable, data }) => {
    const all = checks.flatMap((check) => check.forecasts.filter((item) => item.data === data && item.score).map((item) => item.score));
    if (all.length === 0) return [];
    const points = all.reduce((sum, item) => sum + item.points, 0);
    const average = (name) => all.reduce((sum, item) => sum + item[name] * item.points, 0) / points;
    const rmse = Math.sqrt(all.reduce((sum, item) => sum + item.rmse ** 2 * item.points, 0) / points);
    const naive = Math.sqrt(all.reduce((sum, item) => sum + item.naive_rmse ** 2 * item.points, 0) / points);
    return [{ variable, data, score: { points, rmse, mae: average("mae"), bias: average("bias"), crps: average("crps"), coverage_50: average("coverage_50"), coverage_90: average("coverage_90"), naive_rmse: naive, skill: 1 - rmse / naive } }];
  });
  return { calibration: wanted.calibration, checks, scores, warnings: [] };
}

function score(points, last, bands, times) {
  if (points.length === 0) return null;
  const errors = points.map(({ time, value }) => bands.p50[nearest(times, time)] - value);
  const inside = (low, high) => mean(points.map(({ time, value }) => +(value >= bands[low][nearest(times, time)] && value <= bands[high][nearest(times, time)])));
  const rmse = Math.sqrt(mean(errors.map((error) => error ** 2)));
  const naive = Math.sqrt(mean(points.map(({ value }) => (value - (last?.value ?? 0)) ** 2)));
  const mae = mean(errors.map(Math.abs));
  return { points: points.length, rmse, mae, bias: mean(errors), crps: mae * 0.7, coverage_50: inside("p25", "p75"), coverage_90: inside("p05", "p95"), naive_rmse: naive, skill: 1 - rmse / naive };
}

/** Peels the edge that raises the density most, one constant at a time; a rough form of PRIM. */
export function discover(wanted, { run, span, labelOf }) {
  const { variable, reduce: how = "final", min = null, max = null } = wanted.outcome;
  const count = Math.min(wanted.runs ?? 1000, 500);
  const parameters = Object.fromEntries(Object.keys(wanted.parameters).map((name) => [name, []]));
  const outcome = Array.from({ length: count }, (_, index) => {
    const values = sampled(wanted.parameters, index);
    for (const [name, value] of Object.entries(values)) parameters[name].push(value);
    return reduce(run({ ...wanted.set, ...values })[variable], how, span);
  });
  const interest = outcome.map((value) => (min === null || value >= min) && (max === null || value <= max));
  const total = interest.filter(Boolean).length;
  const names = Object.keys(parameters);
  const found = (pool) => {
    let inside = pool;
    const limits = {};
    const path = [];
    const cases = pool.filter((index) => interest[index]).length;
    const quality = (rows) => ({ coverage: rows.filter((index) => interest[index]).length / (cases || 1), density: rows.filter((index) => interest[index]).length / (rows.length || 1) });
    path.push({ ...quality(inside), restricted: 0 });
    while (inside.length > count * 0.06 && quality(inside).density < 0.93) {
      const cuts = names.flatMap((name) => {
        const values = inside.map((index) => parameters[name][index]);
        return [["min", quantile(values, 0.07)], ["max", quantile(values, 0.93)]].map(([side, at]) => {
          const rows = inside.filter((index) => (side === "min" ? parameters[name][index] >= at : parameters[name][index] <= at));
          return { name, side, at, rows, density: quality(rows).density };
        });
      });
      const best = cuts.reduce((a, b) => (b.density > a.density ? b : a));
      if (best.density <= quality(inside).density || best.rows.length === inside.length) break;
      inside = best.rows;
      limits[best.name] = { min: null, max: null, p_value: 0.001, ...limits[best.name], [best.side]: best.at };
      path.push({ ...quality(inside), restricted: Object.keys(limits).length });
    }
    return { limits, path, inside };
  };
  const everything = outcome.map((_, index) => index);
  const boxes = [];
  let path = [];
  if (total > 0 && total < count) {
    let pool = everything;
    for (let round = 0; round < 2; round += 1) {
      const box = found(pool);
      const hits = box.inside.filter((index) => interest[index]).length;
      if (Object.keys(box.limits).length === 0 || hits < 5) break;
      if (round === 0) path = box.path;
      // The weakest limit of a second box is shown as doubtful, to see the remark.
      if (round === 1) Object.values(box.limits).at(-1).p_value = 0.21;
      boxes.push({ limits: box.limits, coverage: hits / total, density: hits / box.inside.length, mass: box.inside.length / count, runs: box.inside.length });
      const taken = new Set(box.inside);
      pool = pool.filter((index) => !taken.has(index));
      if (pool.filter((index) => interest[index]).length < total * 0.15) break;
    }
  }
  const weight = (name) => {
    const [yes, no] = [true, false].map((side) => parameters[name].filter((_, index) => interest[index] === side));
    const all = parameters[name];
    return yes.length && no.length ? Math.abs(mean(yes) - mean(no)) / (Math.max(...all) - Math.min(...all)) : 1 / names.length;
  };
  const weights = names.map(weight);
  const sum = weights.reduce((a, b) => a + b, 0) || 1;
  return {
    runs: count, failed_runs: 0, outcome: { variable, label: labelOf(variable), reduce: how, min, max }, of_interest: total, boxes, path,
    importance: Object.fromEntries(names.map((name, index) => [name, weights[index] / sum])),
    samples: { parameters, outcome, of_interest: interest },
  };
}

export function information(wanted, { definition, run, span, labelOf, unitOf }) {
  const { variable, goal, reduce: how = "final", label = "" } = wanted.objective;
  const count = Math.min(wanted.runs ?? 2000, 400);
  const sign = goal === "maximize" ? 1 : -1;
  const samples = Array.from({ length: count }, (_, index) => sampled(wanted.uncertain, index));
  const values = wanted.options.map((name) => samples.map((sample) => reduce(run({ ...definition.scenarios?.[name]?.set, ...sample })[variable], how, span)));
  const means = values.map(mean);
  const pick = (list) => list.reduce((best, value, index) => (sign * value > sign * list[best] ? index : best), 0);
  const best = pick(means);
  const winners = samples.map((_, index) => pick(values.map((list) => list[index])));
  const perfect = Math.max(0, sign * (mean(winners.map((option, index) => values[option][index])) - means[best]));
  const curves = {};
  const parameters = {};
  for (const name of Object.keys(wanted.uncertain)) {
    const order = samples.map((_, index) => index).sort((a, b) => samples[a][name] - samples[b][name]);
    const size = Math.ceil(count / 16);
    const groups = Array.from({ length: Math.floor(count / size) }, (_, index) => order.slice(index * size, (index + 1) * size));
    const at = (option, group) => mean(group.map((index) => values[option][index]));
    curves[name] = {
      x: groups.map((group) => mean(group.map((index) => samples[index][name]))),
      options: Object.fromEntries(wanted.options.map((option, index) => [option, groups.map((group) => at(index, group))])),
    };
    const gain = Math.max(0, sign * (mean(groups.map((group) => at(pick(values.map((_, option) => at(option, group))), group))) - means[best]));
    parameters[name] = { value: gain, low: Math.max(0, gain - perfect * 0.12), high: gain + perfect * 0.12, share: perfect > 0 ? Math.min(1, gain / perfect) : 0 };
  }
  return {
    runs: count, failed_runs: 0, objective: { variable, label: label || labelOf(variable), unit: unitOf(variable), goal, reduce: how },
    options: wanted.options.map((name, index) => ({
      name, title: definition.scenarios?.[name]?.title ?? (name === "base" ? "Base" : name), mean: means[index],
      p05: quantile(values[index], 0.05), p95: quantile(values[index], 0.95), best_share: winners.filter((winner) => winner === index).length / count,
    })),
    chosen: wanted.options[best], perfect, parameters, curves,
  };
}
