"""Sensitivity analysis (Monte Carlo, Sobol) and optimisation of one goal, including fits to data.

Everything evaluates whole populations of parameters through :func:`simulate.run_batch`.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from pydantic import TypeAdapter
from scipy import optimize, stats

from .compiler import CompiledModel
from .errors import Issue, ModelError, SimulationError
from .schema import (
    Distribution,
    LogNormal,
    Normal,
    OptimizationSpec,
    SensitivitySpec,
    TimeSpec,
    Triangular,
    Uniform,
)
from .simulate import Progress, SimulationResult, check_size, merge_constants, run, run_batch

PERCENTILES = {"p05": 5, "p25": 25, "p50": 50, "p75": 75, "p95": 95}
_CHUNK_CELLS = 20_000_000  # values held in memory at once per output table
_MAX_SOBOL_RUNS = 2_000_000
_RESAMPLES = 1000  # of the bootstrap behind the Sobol intervals


@dataclass(slots=True)
class SensitivityResult:
    """Percentile bands over time, and final values of every run."""

    spec: SensitivitySpec
    times: np.ndarray
    bands: dict[str, pd.DataFrame]  # output -> columns p05..p95, mean
    parameters: pd.DataFrame  # one row per successful run
    finals: pd.DataFrame
    influence: pd.DataFrame  # Spearman rank correlation, outputs x parameters
    failed_runs: int
    runs: int  # simulations made; more than ``spec.runs`` for sobol
    #: output -> one row per parameter: first, total and the ends of their 95% intervals
    sobol: dict[str, pd.DataFrame] | None = None


@dataclass(slots=True)
class OptimizationResult:
    spec: OptimizationSpec
    parameters: dict[str, float]
    value: float
    baseline: float
    evaluations: int
    history: list[tuple[int, float, float]] = field(default_factory=list)
    runs: list[SimulationResult] = field(default_factory=list)  # base and optimized


def check_constants(compiled: CompiledModel, names: Iterable[str], where: str) -> None:
    unknown = [n for n in names if n not in compiled.constants]
    if unknown:
        raise ModelError([Issue(where, f"'{n}' is not a constant of this model") for n in unknown])


# -- evaluating many parameter sets --------------------------------------------------------


def is_random(compiled: CompiledModel) -> bool:
    """Whether a run depends on the noise seed."""
    return any(n.kind in ("noise", "hybrid") for n in compiled.nodes.values()) or any(
        stock.noise for stock in compiled.model.stocks.values()
    )


def reduce_series(values: np.ndarray, times: np.ndarray, how: str) -> np.ndarray:
    """One number per run from values whose first axis is time."""
    match how:
        case "final":
            return values[-1]  # type: ignore[no-any-return]
        case "integral":
            return np.asarray(np.trapezoid(values, times, axis=0))
        case _:
            return np.asarray(getattr(values, how)(axis=0))


def at_times(values: np.ndarray, times: np.ndarray, wanted: np.ndarray) -> np.ndarray:
    """Linear interpolation along the first axis, holding the ends."""
    if len(times) == 1:
        return np.repeat(values, len(wanted), axis=0)
    right = np.clip(np.searchsorted(times, wanted), 1, len(times) - 1)
    share = np.clip((wanted - times[right - 1]) / (times[right] - times[right - 1]), 0, 1)
    share = share.reshape(-1, *[1] * (values.ndim - 1))
    # Written so that a value on the grid does not depend on its neighbours.
    low = np.where(share < 1, values[right - 1], 0) * (1 - share)
    return np.asarray(low + np.where(share > 0, values[right], 0) * share)


def evaluate(
    compiled: CompiledModel,
    samples: Mapping[str, np.ndarray],
    outputs: Sequence[str],
    summarise: Callable[[np.ndarray, np.ndarray], np.ndarray],
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
    futures: int | None = 1,
) -> np.ndarray:
    """Simulate parameter sets and keep ``summarise(times, values)``, whose last axis is the run.

    Long tables are processed in parts to bound memory. In a model with noise every group of
    ``futures`` consecutive runs meets the same random numbers, so that differences between
    parameter sets are not differences in luck. With None every run has random numbers of its own;
    another call with as many runs and outputs repeats them, so that run ``i`` of both is the same
    future.
    """
    time = time or compiled.model.time
    seed = compiled.model.seed if seed is None else seed
    size = len(next(iter(samples.values())))
    points = time.steps // time.save_every + 1
    part = max(1, _CHUNK_CELLS // (points * max(1, len(outputs))))
    if part < size and futures is not None:
        part = max(1, part // futures) * futures
    found = []
    for start in range(0, size, part):
        stop = min(start + part, size)

        def report(fraction: float, start: int = start, stop: int = stop) -> None:
            if progress is not None:
                progress((start + fraction * (stop - start)) / size)

        block = {name: values[start:stop] for name, values in samples.items()}
        times, values = run_batch(
            compiled, block, outputs, time=time, seed=seed if futures else seed + start,
            progress=report, futures=futures,
        )  # fmt: skip
        with np.errstate(all="ignore"):
            found.append(summarise(times, values))
    return np.concatenate(found, axis=-1)


def constant_samples(
    compiled: CompiledModel,
    overrides: Mapping[str, float] | None,
    chosen: Mapping[str, np.ndarray],
) -> dict[str, np.ndarray]:
    """Chosen values per run, together with the overrides of all other constants."""
    size = len(next(iter(chosen.values())))
    base = merge_constants(compiled, overrides)
    fixed = {k: np.full(size, base[k]) for k in overrides or {} if k not in chosen}
    return {**chosen, **fixed}


# -- distributions -------------------------------------------------------------------------


def quantile(dist: Distribution, u: np.ndarray) -> np.ndarray:
    """Inverse of the distribution function."""
    match dist:
        case Uniform():
            values = dist.min + (dist.max - dist.min) * u
        case Normal():
            low, high = _limits(dist)
            values = stats.truncnorm.ppf(u, low, high, loc=dist.mean, scale=dist.sd)
        case LogNormal():
            values = np.exp(dist.mean + dist.sd * stats.norm.ppf(u))
        case Triangular():
            width = dist.max - dist.min
            values = stats.triang.ppf(u, (dist.mode - dist.min) / width, loc=dist.min, scale=width)
    return np.asarray(values)


def _limits(dist: Normal) -> tuple[float, float]:
    low = -np.inf if dist.min is None else (dist.min - dist.mean) / dist.sd
    high = np.inf if dist.max is None else (dist.max - dist.mean) / dist.sd
    return low, high


def frozen(dist: Distribution) -> Any:
    """The distribution as a SciPy object."""
    match dist:
        case Uniform():
            return stats.uniform(dist.min, dist.max - dist.min)
        case Normal():
            low, high = _limits(dist)
            return stats.truncnorm(low, high, loc=dist.mean, scale=dist.sd)
        case LogNormal():
            return stats.lognorm(dist.sd, scale=math.exp(dist.mean))
        case Triangular():
            width = dist.max - dist.min
            return stats.triang((dist.mode - dist.min) / width, loc=dist.min, scale=width)


def prior_density(definition: Mapping[str, Any], x: np.ndarray) -> np.ndarray:
    """Density at ``x`` of a distribution given as in the model document."""
    dist: Distribution = TypeAdapter(Distribution).validate_python(definition)
    return np.asarray(frozen(dist).pdf(x))


def draw_samples(spec: SensitivitySpec) -> dict[str, np.ndarray]:
    """Parameter values for each run, drawn through the inverse distribution functions."""
    count = len(spec.parameters)
    if spec.sampling == "latin_hypercube":
        unit = stats.qmc.LatinHypercube(d=count, rng=np.random.default_rng(spec.seed)).random(
            spec.runs
        )
    else:
        unit = np.random.default_rng(spec.seed).random((spec.runs, count))
    return _from_unit(spec, unit)


def _from_unit(spec: SensitivitySpec, unit: np.ndarray) -> dict[str, np.ndarray]:
    unit = np.clip(unit, 1e-12, 1 - 1e-12)
    return {
        name: quantile(dist, unit[:, column])
        for column, (name, dist) in enumerate(spec.parameters.items())
    }


# -- sensitivity ---------------------------------------------------------------------------


def run_sensitivity(
    compiled: CompiledModel,
    spec: SensitivitySpec,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> SensitivityResult:
    """Simulate the model over sampled parameters and summarise the spread of outcomes.

    ``sobol`` also attributes the variance of the final values to the parameters. It draws two
    independent tables A and B of ``n`` rows, the next power of two above ``spec.runs``, and for
    every parameter a table equal to A except for that parameter's column, which is from B.
    """
    check_constants(compiled, spec.parameters, "sensitivity.parameters")
    outputs = compiled.resolve_outputs(spec.outputs or compiled.model.stocks)
    if not outputs:
        raise ModelError([Issue("sensitivity.outputs", "choose at least one output")])
    time = time or compiled.model.time
    count, base = len(spec.parameters), spec.runs
    if spec.method == "sobol":
        base = 2 ** math.ceil(math.log2(spec.runs))
        runs = base * (count + 2)
        if runs > _MAX_SOBOL_RUNS:
            message = f"sobol would need {runs:,} simulations (max {_MAX_SOBOL_RUNS:,})"
            raise ModelError([Issue("sensitivity.runs", f"{message}: use fewer runs")])
        # One low-discrepancy sequence over both tables, as Saltelli proposed.
        unit = stats.qmc.Sobol(2 * count, rng=np.random.default_rng(spec.seed)).random(base)
        tables = [unit[:, :count], unit[:, count:]]
        parts = [_from_unit(spec, table) for table in tables]
        share = 2 / (count + 2)  # of the work, for the progress
    else:
        runs, share = spec.runs, 1.0
        parts = [draw_samples(spec)]
    check_size(time, base * len(parts))
    samples = {name: np.concatenate([p[name] for p in parts]) for name in spec.parameters}
    size = base * len(parts)

    # Memory per batch is bounded: outputs are processed in groups when runs are long.
    points = time.steps // time.save_every + 1
    group = max(1, _CHUNK_CELLS // (points * size))
    groups = [outputs[i : i + group] for i in range(0, len(outputs), group)]
    bands: dict[str, pd.DataFrame] = {}
    valid = np.ones(size, dtype=bool)
    lasts: list[np.ndarray] = []
    times = np.empty(0)
    for index, names in enumerate(groups):
        blocks = []
        for number, block in enumerate(parts):

            def part(fraction: float, step: int = index * len(parts) + number) -> None:
                if progress is not None:
                    progress(share * (step + fraction) / (len(groups) * len(parts)))

            full = constant_samples(compiled, overrides, block)
            times, values = run_batch(compiled, full, names, time=time, seed=seed, progress=part)
            blocks.append(values)
        values = np.concatenate(blocks, axis=2) if len(blocks) > 1 else blocks[0]
        good = np.isfinite(values).all(axis=(0, 1))
        valid &= good
        if not good.any():
            raise SimulationError("every sensitivity run failed: check the parameter ranges")
        kept = values if good.all() else values[:, :, good]
        levels = np.percentile(kept, list(PERCENTILES.values()), axis=2)
        means = kept.mean(axis=2)
        for column, name in enumerate(names):
            table = {key: levels[row, :, column] for row, key in enumerate(PERCENTILES)}
            bands[name] = pd.DataFrame(
                {**table, "mean": means[:, column]}, index=pd.Index(times, name="time")
            )
        lasts.append(values[-1].copy())
    if not valid.any():
        raise SimulationError("every sensitivity run failed: check the parameter ranges")
    last = np.concatenate(lasts)  # outputs x runs

    failed = size - int(valid.sum())
    sobol = None
    if spec.method == "sobol":
        # Only the end matters for the indices, so nothing between is saved.
        ends = time.model_copy(update={"save_step": time.steps * time.step})
        mixed = np.empty((count, len(outputs), base))
        for row, name in enumerate(spec.parameters):

            def rest(fraction: float, row: int = row) -> None:
                if progress is not None:
                    progress(share + (1 - share) * (row + fraction) / count)

            swapped = {**parts[0], name: parts[1][name]}
            full = constant_samples(compiled, overrides, swapped)
            _, values = run_batch(compiled, full, outputs, time=ends, seed=seed, progress=rest)
            mixed[row] = values[-1]
        failed += int((~np.isfinite(mixed).all(axis=1)).sum())
        sobol = _sobol_indices(last[:, :base], last[:, base:], mixed, spec, outputs)

    parameters = pd.DataFrame({k: v[valid] for k, v in samples.items()})
    final_frame = pd.DataFrame({name: last[row, valid] for row, name in enumerate(outputs)})
    ranks, parameter_ranks = final_frame.rank(), parameters.rank()
    influence = pd.DataFrame(
        {
            p: [_correlation(parameter_ranks[p].to_numpy(), ranks[o].to_numpy()) for o in outputs]
            for p in parameters
        },
        index=outputs,
    )
    return SensitivityResult(
        spec, times, bands, parameters, final_frame, influence, failed, runs, sobol
    )


def _sobol_indices(
    a: np.ndarray, b: np.ndarray, mixed: np.ndarray, spec: SensitivitySpec, outputs: list[str]
) -> dict[str, pd.DataFrame]:
    """First-order (Saltelli 2010) and total (Jansen 1999) indices with bootstrap intervals.

    ``a`` and ``b`` are outputs x rows, ``mixed`` is parameters x outputs x rows. Rows in which
    any simulation failed are left out.
    """
    good = np.isfinite(a).all(axis=0) & np.isfinite(b).all(axis=0)
    good &= np.isfinite(mixed).all(axis=(0, 1))
    rows = int(good.sum())
    if rows < 2:
        raise SimulationError("too many runs failed for Sobol indices: check the parameter ranges")
    rng = np.random.default_rng([spec.seed, 1])
    found = {}
    # Row 0 weighs all rows equally: the estimate. The others are bootstrap resamples.
    weights = np.vstack(
        [np.ones(rows), rng.multinomial(rows, np.full(rows, 1 / rows), size=_RESAMPLES)]
    ) if rows <= 4096 else None  # fmt: skip
    for index, name in enumerate(outputs):
        centre = np.concatenate([a[index, good], b[index, good]]).mean()
        fa, fb = a[index, good] - centre, b[index, good] - centre
        fm = mixed[:, index, good] - centre
        # Per row: value, square, and the terms of both estimators for every parameter.
        terms = np.vstack([(fa + fb) / 2, (fa**2 + fb**2) / 2, fb * (fm - fa), (fa - fm) ** 2 / 2])
        if weights is not None:
            means = weights @ terms.T / rows
        else:  # resampling in small blocks keeps the memory small
            draws = [terms.mean(axis=1)]
            for _ in range(_RESAMPLES):
                draws.append(terms[:, rng.integers(rows, size=rows)].mean(axis=1))
            means = np.array(draws)
        variance = means[:, 1] - means[:, 0] ** 2
        scale = max(float(np.abs(a[index, good]).max()), float(np.abs(b[index, good]).max()))
        if variance[0] <= (1e-12 * scale) ** 2:  # a constant output: nothing to explain
            shares = np.zeros((len(means), 2 * len(mixed)))
        else:
            shares = means[:, 2:] / np.maximum(variance, 1e-300)[:, None]
        low, high = np.percentile(shares[1:], [2.5, 97.5], axis=0)
        k = len(mixed)
        found[name] = pd.DataFrame(
            {
                "first": shares[0, :k], "first_low": low[:k], "first_high": high[:k],
                "total": shares[0, k:], "total_low": low[k:], "total_high": high[k:],
            },
            index=list(spec.parameters),
        )  # fmt: skip
    return found


def _correlation(a: np.ndarray, b: np.ndarray) -> float:
    if a.std() == 0 or b.std() == 0:
        return 0.0
    return float(np.corrcoef(a, b)[0, 1])


# -- local searches that evaluate many points at once --------------------------------------

Costs = Callable[[np.ndarray], np.ndarray]
"""Points as rows -> one cost per row, infinite where the model fails."""


def refine(
    costs: Costs,
    start: np.ndarray,
    value: float,
    low: np.ndarray,
    high: np.ndarray,
    radius: float,
    rng: np.random.Generator,
    rounds: int = 100,
) -> tuple[np.ndarray, float]:
    """Minimise from a good point: a parallel pattern search helped by quadratic models.

    Each round evaluates points around the best one in random perpendicular directions, which
    works for kinks and jumps, and the minimum of a quadratic fitted to all nearby points, which
    converges fast where the cost is smooth.
    """
    size = len(start)
    best, points, values = start.copy(), start[None, :], np.array([value])
    first, idle, smooth = radius, 0, False
    for _ in range(rounds):
        axes, _ = np.linalg.qr(rng.standard_normal((size, size)))
        signs = rng.choice([-1.0, 1.0], size=(size, 1))
        trials = [best + radius * signs * axes]
        if not smooth:  # look in every direction
            trials.append(best - radius * signs * axes)
        guesses = 0
        distance = np.abs(points - best).max(axis=1)
        near = (distance <= 2.5 * radius) & np.isfinite(values)
        if near.sum() > size + 1:
            guess = _quadratic_minimum(
                (points[near] - best) / radius, values[near] - value,
                np.maximum((low - best) / radius, -2), np.minimum((high - best) / radius, 2),
            )  # fmt: skip
            trials.insert(0, best + radius * np.outer([1.0, 0.5], guess))
            guesses = 2
        batch = np.clip(np.concatenate(trials), low, high)
        found = costs(batch)
        points, values = np.concatenate([points, batch]), np.concatenate([values, found])
        winner = int(np.argmin(found))
        if found[winner] < value:
            gain, moved = value - found[winner], float(np.abs(batch[winner] - best).max())
            best, value, smooth = batch[winner], float(found[winner]), winner < guesses
            idle = idle + 1 if gain <= 1e-14 * abs(value) else 0
            # Keep the size of the neighbourhood in proportion to the steps that succeed.
            radius = min(first, 2 * radius) if moved > 0.9 * radius else max(moved, radius / 3)
        elif smooth:
            smooth = False
        else:
            radius /= 3
        if radius < 1e-8 or idle >= 3:
            break
    return best, value


def _quadratic_minimum(
    x: np.ndarray, y: np.ndarray, low: np.ndarray, high: np.ndarray
) -> np.ndarray:
    """Minimum within bounds of the quadratic closest to the points (least change if few)."""
    size = x.shape[1]
    rows, columns = np.triu_indices(size)
    design = np.hstack([np.ones((len(x), 1)), x, x[:, rows] * x[:, columns]])
    # Near points matter more: far ones say little about the minimum.
    weight = 1 / (0.1 + np.abs(x).max(axis=1))
    fitted = np.linalg.lstsq(design * weight[:, None], y * weight, rcond=1e-10)[0]
    slope, curve = fitted[1 : size + 1], np.zeros((size, size))
    curve[rows, columns] = fitted[size + 1 :]
    curve += curve.T
    scale = max(float(np.abs(fitted[1:]).max()), 1e-300)
    slope, curve = slope / scale, curve / scale
    starts = [np.zeros(size), np.clip(x[int(np.argmin(y))], low, high)]
    answers = [
        optimize.minimize(
            lambda s: (float(slope @ s + 0.5 * s @ curve @ s), slope + curve @ s),
            begin, jac=True, method="L-BFGS-B", bounds=list(zip(low, high, strict=True)),
        )
        for begin in starts
    ]  # fmt: skip
    return np.asarray(min(answers, key=lambda a: float(a.fun)).x)


@dataclass(slots=True)
class LeastSquares:
    """Outcome of :func:`least_squares`, one row per start."""

    points: np.ndarray
    costs: np.ndarray
    covariance: np.ndarray  # inverse of the Gauss-Newton curvature


def least_squares(
    residuals: Callable[[np.ndarray], np.ndarray],
    starts: np.ndarray,
    low: np.ndarray,
    high: np.ndarray,
    *,
    cost: Costs | None = None,
    weights: Callable[[np.ndarray], np.ndarray] | None = None,
    rounds: int = 30,
    step: float = 1e-4,
) -> LeastSquares:
    """Levenberg-Marquardt from several starts, with all their simulations in shared batches.

    ``residuals`` maps points (rows) to rows of residuals, NaN where the model fails. ``cost``
    turns residuals into the number to minimise, by default the sum of squares; ``weights``
    gives the factor of each residual for which the weighted squares have the same slope.
    """
    size = starts.shape[1]
    points = np.clip(starts, low, high)

    def total(rows: np.ndarray) -> np.ndarray:
        found = (rows**2).sum(axis=1) if cost is None else cost(rows)
        return np.where(np.isfinite(found), found, np.inf)

    current = residuals(points)
    costs = total(current)
    covariance = np.tile(np.eye(size), (len(points), 1, 1))
    active = np.isfinite(costs)
    damping = np.zeros(len(points))
    for _ in range(rounds):
        chosen = np.flatnonzero(active)
        if not len(chosen):
            break
        up = np.minimum(points[chosen, None, :] + step * np.eye(size), high)
        down = np.maximum(points[chosen, None, :] - step * np.eye(size), low)
        moved = residuals(np.concatenate([up, down]).reshape(-1, size))
        moved = moved.reshape(2, len(chosen), size, -1)
        trials, owners = [], []
        for row, index in enumerate(chosen):
            here = current[index]
            above = np.where(np.isfinite(moved[0, row]), moved[0, row], here)
            below = np.where(np.isfinite(moved[1, row]), moved[1, row], here)
            width = np.einsum("jj->j", up[row] - down[row])
            slope = ((above - below) / width[:, None]).T
            factor = np.ones(len(here)) if weights is None else weights(here)
            left, right = slope * factor[:, None], -here * factor
            normal = left.T @ left
            covariance[index] = np.linalg.pinv(normal, hermitian=True)
            scale = np.sqrt(np.maximum(np.diag(normal), 1e-12 * max(np.diag(normal).max(), 1e-300)))
            room = low - points[index], high - points[index]
            for extra in (0.0, 1e-3, 0.1, 10.0):
                shrink = np.diag(np.sqrt(extra * 100 ** damping[index]) * scale)
                rows, target = np.vstack([left, shrink]), np.concatenate([right, np.zeros(size)])
                move = np.linalg.lstsq(rows, target, rcond=1e-12)[0]
                if (move < room[0]).any() or (move > room[1]).any():
                    # Bounds need a strict interior; a parameter on its bound gets a sliver.
                    limits = room[0] - 1e-12, room[1] + 1e-12
                    move = optimize.lsq_linear(rows, target, bounds=limits).x
                trials.append(np.clip(points[index] + move, low, high))
                owners.append(index)
        batch, owner = np.array(trials), np.array(owners)
        found = residuals(batch)
        values = total(found)
        for index in chosen:
            mine = np.flatnonzero(owner == index)
            winner = mine[int(np.argmin(values[mine]))]
            gain = costs[index] - values[winner]
            if gain > 0:
                far = float(np.abs(batch[winner] - points[index]).max())
                points[index], current[index] = batch[winner], found[winner]
                costs[index], damping[index] = values[winner], 0
                active[index] = far > 1e-10 and gain > 1e-12 * abs(values[winner])
            else:
                damping[index] += 1
                active[index] = damping[index] < 3
    return LeastSquares(points, costs, covariance)


# -- optimisation --------------------------------------------------------------------------


class _Finished(Exception):
    """Stops the optimiser when the evaluation budget is used."""


def observed_points(
    compiled: CompiledModel, name: str, time: TimeSpec, where: str
) -> tuple[np.ndarray, np.ndarray]:
    """The points of a data series that lie within the run."""
    series = compiled.model.data.get(name)
    if series is None:
        raise ModelError([Issue(where, f"unknown data series '{name}'")])
    times, values = np.array(series.numbers), np.array(series.values)
    inside = (times >= time.start) & (times <= time.stop)
    if not inside.any():
        raise ModelError([Issue(where, "no data points within the run")])
    return times[inside], values[inside]


def check_scalar(compiled: CompiledModel, name: str, where: str) -> None:
    """``name`` must be one simulated quantity."""
    if name not in compiled.outputs:
        found = compiled.resolve_outputs([name])  # unknown names raise here
        raise ModelError([Issue(where, f"choose one array element, such as {found[0]}")])


def run_optimization(
    compiled: CompiledModel,
    spec: OptimizationSpec,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> OptimizationResult:
    """Search the parameter bounds: a global search first, then a local refinement.

    At most ``max_evaluations`` simulations are made. Differential evolution uses up to 60% of
    them; fits then follow the slope of the residuals and other goals a pattern search.
    """
    check_constants(compiled, spec.parameters, "optimization.parameters")
    check_scalar(compiled, spec.variable, "optimization.variable")
    horizon = time or compiled.model.time
    base = dict(overrides or {})
    names = list(spec.parameters)
    low = np.array([b[0] for b in spec.parameters.values()])
    high = np.array([b[1] for b in spec.parameters.values()])
    sign = -1.0 if spec.goal == "maximize" else 1.0
    observed: tuple[np.ndarray, np.ndarray] | None = None
    if spec.goal == "fit":
        observed = observed_points(compiled, spec.data or "", horizon, "optimization.data")

    def summarise(times: np.ndarray, values: np.ndarray) -> np.ndarray:
        """Residuals of a fit, or the objective: rows x runs."""
        series = values[:, 0]
        broken = ~np.isfinite(series).all(axis=0)
        if observed is None:
            found = np.atleast_2d(reduce_series(series, times, spec.reduce))
        else:
            found = at_times(series, times, observed[0]) - observed[1][:, None]
        return np.where(broken, np.nan, found)

    def objective(rows: np.ndarray) -> np.ndarray:
        if observed is None:
            return rows[0]  # type: ignore[no-any-return]
        return np.asarray(np.sqrt(np.mean(rows**2, axis=0)))

    history: list[tuple[int, float, float]] = []
    best_value, best_point = math.inf, np.empty(0)
    budget = spec.max_evaluations

    def simulate(unit: np.ndarray) -> np.ndarray:
        """Evaluate points of the unit cube (rows) while the budget lasts."""
        nonlocal best_value, best_point
        done = len(history)
        points = low + np.clip(unit[: budget - done], 0, 1) * (high - low)
        if not len(points):
            raise _Finished

        def part(fraction: float) -> None:
            if progress is not None:
                progress((done + fraction * len(points)) / budget * 0.98)

        samples = constant_samples(compiled, base, dict(zip(names, points.T, strict=True)))
        rows = evaluate(
            compiled, samples, [spec.variable], summarise, time=time, seed=seed, progress=part
        )
        for point, value in zip(points, objective(rows).tolist(), strict=True):
            # A run that fails is an infeasible corner of the search space.
            if math.isfinite(value) and sign * value < best_value:
                best_value, best_point = sign * value, point
            value = value if math.isfinite(value) else math.nan
            history.append((len(history) + 1, value, sign * best_value))
        if len(points) < len(unit):
            raise _Finished
        return rows

    def costs(unit: np.ndarray) -> np.ndarray:
        found = sign * objective(simulate(unit))
        return np.where(np.isfinite(found), found, np.inf)

    before = run(compiled, base, time=time, seed=seed, name="base", title="Base")
    size = max(5, min(15, budget // (8 * len(names))))
    rng = np.random.default_rng(spec.seed)
    zeros, ones = np.zeros(len(names)), np.ones(len(names))
    try:
        optimize.differential_evolution(
            lambda x: np.minimum(costs(x.T), 1e300),
            [(0.0, 1.0)] * len(names),
            popsize=size,
            maxiter=max(1, int(budget * 0.6) // (size * len(names)) - 1),
            rng=rng,
            polish=False,
            tol=1e-8,
            vectorized=True,
            updating="deferred",
        )
        if best_point.size:
            unit = (best_point - low) / (high - low)
            if observed is not None:
                fitted = least_squares(lambda x: simulate(x).T, unit[None, :], zeros, ones)
                unit = fitted.points[0]
            spread = float(np.abs(observed[1]).max()) if observed is not None else 0.0
            if best_value > 1e-10 * spread or observed is None:
                refine(costs, unit, best_value, zeros, ones, 0.1, rng, rounds=budget)
    except _Finished:
        pass
    if not best_point.size:
        raise SimulationError("no parameter values in the given bounds produce a valid run")
    best = dict(zip(names, best_point.tolist(), strict=True))
    after = run(
        compiled, {**base, **best}, time=time, seed=seed, name="optimized", title="Optimized"
    )
    if progress is not None:
        progress(1.0)
    column = before.frame[[spec.variable]]
    start = summarise(column.index.to_numpy(dtype=float), column.to_numpy()[:, :, None])
    return OptimizationResult(
        spec, best, sign * best_value, float(objective(start)[0]), len(history), history,
        [before, after],
    )  # fmt: skip
