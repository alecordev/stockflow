"""Scenario discovery: which combinations of conditions lead to an outcome.

The boxes come from the patient rule induction method, PRIM (Friedman and Fisher 1999), used as
Bryant and Lempert (2010) proposed for policies under deep uncertainty.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats

from .analysis import (
    check_constants,
    check_scalar,
    constant_samples,
    draw_samples,
    evaluate,
    reduce_series,
)
from .compiler import CompiledModel
from .decisions import MAX_STEPS
from .errors import Issue, ModelError, SimulationError
from .schema import DiscoverySpec, SensitivitySpec, TimeSpec
from .simulate import Progress, merge_constants

PEEL = 0.05  # share of the runs of a box that one step removes
PASTE = 0.01
SUPPORT = 0.05  # smallest box, as a share of the runs
#: Bryant and Lempert suggest 0.05 for a box that a person chose. An automatic search tries many
#: boxes: in pure noise 0.05 lets one of five searches find something, 0.001 about one of fifty.
SIGNIFICANT = 0.001
MAX_BOXES = 4
_PAIRED = 8  # parameters of which every pair is tried


@dataclass(frozen=True, slots=True)
class Limit:
    """Range of one parameter in a box; None where it is not limited."""

    min: float | None
    max: float | None
    p_value: float  # chance of such a density if this limit did not matter


@dataclass(frozen=True, slots=True)
class Box:
    limits: dict[str, Limit]
    coverage: float  # share of all cases of interest that are inside
    density: float  # share of the runs inside that are of interest
    mass: float  # share of all runs that are inside
    runs: int


@dataclass(slots=True)
class DiscoveryResult:
    spec: DiscoverySpec
    parameters: pd.DataFrame  # one row per successful run
    outcome: np.ndarray
    of_interest: np.ndarray
    boxes: list[Box]
    path: list[tuple[float, float, int]]  # coverage, density, restricted parameters
    importance: dict[str, float]
    runs: int
    failed_runs: int
    times: np.ndarray


def run_discovery(
    compiled: CompiledModel,
    spec: DiscoverySpec,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> DiscoveryResult:
    """Simulate sampled conditions and describe those in which the outcome occurs.

    ``spec.set`` goes before ``overrides``. In a model with noise every run has its own.
    """
    time = time or compiled.model.time
    check_constants(compiled, {**spec.parameters, **spec.set}, "discovery")
    check_scalar(compiled, spec.outcome.variable, "discovery.outcome")
    check_work(spec.runs, time, "discovery.runs")
    fixed = {**(overrides or {}), **spec.set}
    merge_constants(compiled, fixed)
    sampled = draw_samples(
        SensitivitySpec(runs=spec.runs, seed=spec.seed, parameters=spec.parameters)
    )
    goal = spec.outcome

    def summarise(times: np.ndarray, values: np.ndarray) -> np.ndarray:
        found = reduce_series(values[:, 0], times, goal.reduce)
        return np.where(np.isfinite(values).all(axis=(0, 1)), found, np.nan)

    def part(fraction: float) -> None:
        if progress is not None:
            progress(0.95 * fraction)

    outcome = evaluate(
        compiled, constant_samples(compiled, fixed, sampled), [goal.variable], summarise,
        time=time, seed=seed, progress=part, futures=None,
    )  # fmt: skip
    good = np.isfinite(outcome)
    if not good.any():
        raise SimulationError("every run failed: check the ranges of the parameters")
    outcome = outcome[good]
    wanted = np.ones(len(outcome), dtype=bool)
    if goal.min is not None:
        wanted &= outcome >= goal.min
    if goal.max is not None:
        wanted &= outcome <= goal.max
    table = pd.DataFrame({name: values[good] for name, values in sampled.items()})
    boxes, path = find_boxes(table, wanted)
    # When all runs agree, the outcome itself still tells which parameters matter.
    target = wanted.astype(float) if 0 < wanted.sum() < len(wanted) else outcome
    shares = importance(table.to_numpy(), target)
    if progress is not None:
        progress(1.0)
    return DiscoveryResult(
        spec, table, outcome, wanted, boxes, path,
        dict(zip(table.columns, shares.tolist(), strict=True)), spec.runs,
        int((~good).sum()), time.saved_times,
    )  # fmt: skip


def check_work(simulations: int, time: TimeSpec, where: str) -> None:
    if simulations * time.steps > MAX_STEPS:
        message = (
            f"{simulations:,} simulations of {time.steps:,} steps are too much work: use fewer "
            "runs or a larger time step"
        )
        raise ModelError([Issue(where, message)])


# -- boxes ---------------------------------------------------------------------------------


@dataclass(slots=True)
class _Limits:
    """A box: the smallest and largest value that it contains of each parameter."""

    low: np.ndarray
    high: np.ndarray

    def copy(self) -> _Limits:
        return _Limits(self.low.copy(), self.high.copy())

    def inside(self, x: np.ndarray) -> np.ndarray:
        return np.asarray(((x >= self.low) & (x <= self.high)).all(axis=1))

    @property
    def sides(self) -> list[tuple[int, bool]]:
        """Limited sides as (parameter, is it the lower one)."""
        return [(int(c), True) for c in np.flatnonzero(np.isfinite(self.low))] + [
            (int(c), False) for c in np.flatnonzero(np.isfinite(self.high))
        ]

    def without(self, sides: list[tuple[int, bool]]) -> _Limits:
        found = self.copy()
        for column, lower in sides:
            if lower:
                found.low[column] = -np.inf
            else:
                found.high[column] = np.inf
        return found


def find_boxes(
    table: pd.DataFrame, of_interest: np.ndarray
) -> tuple[list[Box], list[tuple[float, float, int]]]:
    """Boxes that hold the cases of interest, and the trade-off along the search of the first.

    Peeling is greedy, and two separate regions can lead it astray. So it is also tried with each
    pair of the most important parameters alone, and from each half of these parameters. Of all
    boxes on these paths the one that agrees best with the outcome (Cohen's kappa) is taken,
    which balances coverage and density for rare and for common outcomes. The search then repeats
    without the runs inside it.
    """
    x, y = table.to_numpy(dtype=float), np.asarray(of_interest, dtype=bool)
    total, size = int(y.sum()), len(y)
    if total == 0 or total == size:
        return [], []
    boxes: list[Box] = []
    path: list[tuple[float, float, int]] = []
    left = np.ones(size, dtype=bool)
    while len(boxes) < MAX_BOXES:
        rest_x, rest_y = x[left], y[left]
        cases = int(rest_y.sum())
        if cases < max(5, 0.05 * total) or cases == len(rest_y):
            break
        smallest = max(5, math.ceil(min(SUPPORT * size, 0.5 * cases)))
        everything = list(range(x.shape[1]))
        strong = np.argsort(-importance(rest_x, rest_y.astype(float)), kind="stable")[:_PAIRED]
        whole = _Limits(np.full(x.shape[1], -np.inf), np.full(x.shape[1], np.inf))
        searches = [(whole, everything)]
        if len(everything) > 2:
            searches += [(whole, list(p)) for p in itertools.combinations(strong.tolist(), 2)]
        for column in strong.tolist():
            lower, upper = whole.copy(), whole.copy()
            lower.high[column] = upper.low[column] = float(np.median(rest_x[:, column]))
            searches += [(lower, everything), (upper, everything)]
        trails = [_peel(rest_x, rest_y, smallest, *search) for search in searches]
        scored = [max((_agreement(b, rest_x, rest_y), i) for i, b in enumerate(t)) for t in trails]
        choice = max(range(len(trails)), key=lambda n: scored[n][0])
        trail = trails[choice]
        if not boxes:
            for limits in trail if trail[0] is whole else [whole, *trail]:
                inside = limits.inside(rest_x)
                hits = int(rest_y[inside].sum())
                restricted = len({column for column, _ in limits.sides})
                path.append((hits / total, hits / int(inside.sum()), restricted))
        limits = trail[scored[choice][1]]
        limits = _drop_chance(_paste(limits, rest_x, rest_y), rest_x, rest_y)
        inside = limits.inside(rest_x)
        if not limits.sides or rest_y[inside].sum() < 0.05 * total:
            break
        boxes.append(_describe(limits, list(map(str, table)), x, y, rest_x, rest_y))
        left &= ~limits.inside(x)
    return boxes, path


def _agreement(limits: _Limits, x: np.ndarray, y: np.ndarray) -> float:
    """Cohen's kappa of being inside and being of interest: 1 is perfect, 0 is chance."""
    inside = limits.inside(x)
    box, cases = float(inside.mean()), float(y.mean())
    both = float((inside & y).mean())
    return 2 * (both - box * cases) / (box + cases - 2 * box * cases)


def _peel(
    x: np.ndarray, y: np.ndarray, smallest: int, now: _Limits, allowed: list[int]
) -> list[_Limits]:
    """Cut thin slices off, each time the one that leaves the highest density."""
    trail = [now]
    while True:
        inside = now.inside(x)
        here, hits = x[inside], y[inside]
        count = len(here)
        slice_ = max(1, int(PEEL * count))
        if count == 0 or hits.all() or count - slice_ < smallest:
            return trail
        best: tuple[float, int, int, bool, float] | None = None
        for column in allowed:
            values = here[:, column]
            ends = np.partition(values, [slice_, count - 1 - slice_])
            for lower, edge in ((True, ends[slice_]), (False, ends[count - 1 - slice_])):
                kept = values >= edge if lower else values <= edge
                left = int(kept.sum())
                if left == count or left < smallest:  # equal values cannot be separated
                    continue
                choice = (float(hits[kept].mean()), left, -column, lower, float(edge))
                if best is None or choice > best:
                    best = choice
        if best is None:
            return trail
        now = now.copy()
        _, _, place, lower, edge = best
        (now.low if lower else now.high)[-place] = edge
        trail.append(now)


def _paste(limits: _Limits, x: np.ndarray, y: np.ndarray) -> _Limits:
    """Move limits outwards again while this improves the agreement."""
    score = _agreement(limits, x, y)
    while True:
        count = int(limits.inside(x).sum())
        slice_ = max(1, int(PASTE * count))
        best = None
        for side in limits.sides:
            column, lower = side
            open_ = limits.without([side]).inside(x)
            values = x[open_, column]
            if lower:
                outside = np.sort(values[values < limits.low[column]])[::-1]
            else:
                outside = np.sort(values[values > limits.high[column]])
            trial = limits.copy()
            # Without anything beyond, the limit has no meaning.
            edge = outside[slice_ - 1] if len(outside) > slice_ else (-np.inf if lower else np.inf)
            (trial.low if lower else trial.high)[column] = edge
            found = _agreement(trial, x, y)
            if found > score or not len(outside):
                best, score = trial, found
                if not len(outside):
                    break
        if best is None:
            return limits
        limits = best


def _chance(limits: _Limits, sides: list[tuple[int, bool]], x: np.ndarray, y: np.ndarray) -> float:
    """Quasi p-value: the chance of as many cases in the box if these sides did not matter."""
    inside, wider = limits.inside(x), limits.without(sides).inside(x)
    share = float(y[wider].mean())
    return float(stats.binom.sf(int(y[inside].sum()) - 1, int(inside.sum()), share))


def _drop_chance(limits: _Limits, x: np.ndarray, y: np.ndarray) -> _Limits:
    """Remove the sides that could be the work of chance, the least certain first."""
    while limits.sides:
        chances = {side: _chance(limits, [side], x, y) for side in limits.sides}
        worst = max(chances, key=lambda side: chances[side])
        if chances[worst] < SIGNIFICANT:
            break
        limits = limits.without([worst])
    return limits


def _describe(
    limits: _Limits, columns: list[str], x: np.ndarray, y: np.ndarray,
    rest_x: np.ndarray, rest_y: np.ndarray,
) -> Box:  # fmt: skip
    """Statistics over all runs; p-values over those that earlier boxes left."""
    edges = limits.copy()
    found = {}
    for column in sorted({c for c, _ in limits.sides}):
        sides = [s for s in limits.sides if s[0] == column]
        chance = _chance(limits, sides, rest_x, rest_y)
        for side in sides:
            # The limit lies between the last run inside and the first one outside.
            values = rest_x[limits.without([side]).inside(rest_x), column]
            if side[1]:
                edge = limits.low[column]
                edges.low[column] = (edge + values[values < edge].max(initial=-np.inf)) / 2
            else:
                edge = limits.high[column]
                edges.high[column] = (edge + values[values > edge].min(initial=np.inf)) / 2
        low, high = float(edges.low[column]), float(edges.high[column])
        if math.isinf(low) and math.isinf(high):
            continue  # nothing lies beyond it any more
        found[columns[column]] = Limit(
            low if math.isfinite(low) else None, high if math.isfinite(high) else None, chance
        )
    inside = edges.inside(x)
    hits, runs = int(y[inside].sum()), int(inside.sum())
    return Box(found, hits / int(y.sum()), hits / runs, runs / len(y), runs)


# -- importance ----------------------------------------------------------------------------

_MAX_ROWS = 4000
_MAX_TERMS = 4000
_MAX_CHOSEN = 80


def importance(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Shapley effects: a fair division of the variance of ``y``, which adds up to 1.

    ``y`` is written as a sum of orthogonal polynomials of the parameters (Legendre polynomials
    of their ranks). The variance of a term with several parameters is an interaction, and is
    shared equally among them; for independent parameters that is the Shapley effect (Owen
    2014). Terms enter one by one while they explain more than chance would, by the extended
    Bayesian information criterion, so a parameter without influence normally gets exactly 0.
    """
    rows, count = x.shape
    found = np.zeros(count)
    scale = float(np.abs(y).max(initial=0.0))
    if rows < 3 or float(np.ptp(y)) <= 1e-12 * scale:
        return found  # nothing varies, so nothing can be explained
    if count == 1:
        return np.ones(1)
    x, y = x[:_MAX_ROWS], y[:_MAX_ROWS]
    rows = len(y)
    unit = 2 * (stats.rankdata(x, axis=0) - 0.5) / rows - 1
    powers = [
        math.sqrt(2 * n + 1) * np.polynomial.legendre.Legendre.basis(n)(unit) for n in range(7)
    ]
    terms = _terms(count)
    design = np.empty((rows, len(terms)))
    for number, term in enumerate(terms):
        design[:, number] = math.prod(powers[degree][:, column] for column, degree in term)
    design -= design.mean(axis=0)
    design /= np.linalg.norm(design, axis=0)
    left = y - y.mean()
    whole = float(left @ left)
    if whole <= 0:
        return found
    chosen: list[int] = []
    basis = np.empty((rows, _MAX_CHOSEN))
    best, best_size, idle = 0.0, 0, 0
    for size in range(1, min(_MAX_CHOSEN, rows // 10, len(terms)) + 1):
        gains = np.abs(design.T @ left)
        gains[chosen] = 0
        term_ = int(gains.argmax())
        column = design[:, term_].copy()
        for _ in range(2):  # twice, against rounding
            column -= basis[:, : size - 1] @ (basis[:, : size - 1].T @ column)
        length = float(np.linalg.norm(column))
        if length < 1e-8:
            break
        basis[:, size - 1] = column / length
        chosen.append(term_)
        left = left - basis[:, size - 1] * float(basis[:, size - 1] @ left)
        rest = max(float(left @ left), 1e-14 * whole)
        criterion = rows * math.log(rest / whole) + size * (math.log(rows) + 2 * _log(len(terms)))
        if criterion < best:
            best, best_size, idle = criterion, size, 0
        else:
            idle += 1
        if idle >= 5 or rest <= 1e-14 * whole:
            break
    # Without any clear term the strongest one is the best guess there is.
    chosen = chosen[: max(best_size, 1)]
    weights = np.linalg.lstsq(design[:, chosen], y - y.mean(), rcond=None)[0] ** 2
    for number, weight in zip(chosen, weights.tolist(), strict=True):
        for column_, _ in terms[number]:
            found[column_] += weight / len(terms[number])
    return np.asarray(found / found.sum())


def _log(value: int) -> float:
    return math.log(max(value, 1))


def _terms(count: int) -> list[tuple[tuple[int, int], ...]]:
    """Products of (parameter, degree): alone up to degree 6, then interactions while they fit."""
    found: list[tuple[tuple[int, int], ...]] = [
        ((c, degree),) for c in range(count) for degree in range(1, 7)
    ]
    pairs = list(itertools.combinations(range(count), 2))
    for total in range(2, 7):
        group = [((a, d), (b, total - d)) for a, b in pairs for d in range(1, total)]
        if total > 2 and len(found) + len(group) > _MAX_TERMS:
            break
        found += group
        if total == 3:
            triples = math.comb(count, 3)
            if len(found) + triples <= _MAX_TERMS:
                found += [
                    ((a, 1), (b, 1), (c, 1)) for a, b, c in itertools.combinations(range(count), 3)
                ]
    return found
