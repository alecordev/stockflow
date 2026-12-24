"""Bayesian calibration, robust policies with several goals, and tests of a model.

All three evaluate whole populations of parameters at once through
:func:`stockflow.analysis.evaluate`.
"""

from __future__ import annotations

import ast
import itertools
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

import numpy as np
import pandas as pd
from scipy import special, stats

from .analysis import (
    PERCENTILES,
    at_times,
    check_constants,
    check_scalar,
    constant_samples,
    draw_samples,
    evaluate,
    frozen,
    is_random,
    least_squares,
    observed_points,
    reduce_series,
    refine,
)
from .compiler import CompiledModel
from .errors import ExpressionError, Issue, ModelError, SimulationError
from .expressions import (
    BUILTINS,
    FUNCTIONS,
    REDUCTIONS,
    STATEFUL,
    Emitter,
    calls,
    expand,
    flat_id,
    function_name,
    names,
    parse,
)
from .runtime import VECTOR, make_table
from .schema import (
    CalibrationSpec,
    Constraint,
    Distribution,
    LogNormal,
    ModelTest,
    Normal,
    Objective,
    Observation,
    PolicySpec,
    SensitivitySpec,
    TimeSpec,
    Uniform,
)
from .simulate import Progress, SimulationResult, merge_constants, run
from .units import check_units, parse_unit

GROUPS = 4  # independent ensembles, so that their agreement means something
MAX_SIMULATIONS = 2_000_000
MAX_STEPS = 20_000_000_000  # simulations x time steps
_BAND_DRAWS = 1000


# -- calibration ---------------------------------------------------------------------------


@dataclass(slots=True)
class CalibrationResult:
    """Draws from the posterior distribution and what they say about each parameter."""

    spec: CalibrationSpec
    #: One row per parameter: mean, sd, p05, p50, p95, best, before, rhat, ess.
    parameters: pd.DataFrame
    samples: pd.DataFrame  # one row per draw
    acceptance: float
    converged: bool
    evaluations: int
    times: np.ndarray
    bands: dict[str, pd.DataFrame]  # observed variable -> columns p05..p95, mean
    observed: pd.DataFrame  # columns variable, data, time, value
    runs: list[SimulationResult] = field(default_factory=list)  # base and best


class _Prior:
    """Maps standard normal coordinates ``z`` to parameters.

    In these coordinates every prior is the same standard normal distribution. There are no
    bounds, all parameters have the same scale, and a parameter about which the data say nothing
    stays well behaved.
    """

    def __init__(self, parameters: Mapping[str, Distribution]) -> None:
        self.names = list(parameters)
        self.dists = list(parameters.values())
        self.frozen = [frozen(d) for d in self.dists]

    def values(self, z: np.ndarray) -> np.ndarray:
        found = np.empty_like(z)
        for column, (dist, law) in enumerate(zip(self.dists, self.frozen, strict=True)):
            x = z[:, column]
            match dist:
                case Normal(min=None, max=None):
                    found[:, column] = dist.mean + dist.sd * x
                case LogNormal():
                    found[:, column] = np.exp(dist.mean + dist.sd * x)
                case Uniform():
                    found[:, column] = dist.min + (dist.max - dist.min) * special.ndtr(x)
                case _:
                    # Each half from its own tail, where small probabilities keep their digits.
                    tail = special.ndtr(-np.abs(x))
                    found[:, column] = np.where(x > 0, law.isf(tail), law.ppf(tail))
        return found

    def log_density(self, values: np.ndarray) -> np.ndarray:
        """Density of the parameters themselves, which defines the best estimate."""
        parts = [law.logpdf(values[:, c]) for c, law in enumerate(self.frozen)]
        return np.asarray(np.sum(parts, axis=0))


class _Likelihood:
    """Residuals of all observations and the logarithm of their probability.

    An error of unknown size is integrated out. Its prior is a scaled inverse chi-squared
    distribution with one degree of freedom: it weighs as much as one measurement, with an error
    of 5% of the spread of the data. The probability is then that of a Student distribution.
    """

    def __init__(
        self, observations: Sequence[Observation], compiled: CompiledModel, time: TimeSpec
    ) -> None:
        self.parts: list[tuple[Observation, np.ndarray, np.ndarray, float]] = []
        issues = []
        rows = []
        for index, item in enumerate(observations):
            where = f"calibration.observations.{index}"
            check_scalar(compiled, item.variable, where)
            times, values = observed_points(compiled, item.data, time, where)
            rows += [(item.variable, item.data, t, v) for t, v in zip(times, values, strict=True)]
            if item.error == "lognormal":
                if (values <= 0).any():
                    issues.append(Issue(where, "lognormal errors need data above zero"))
                    continue
                values = np.log(values)
            spread = float(values.std())
            if spread == 0:
                spread = 1.0 if item.error == "lognormal" else float(np.abs(values).max()) or 1.0
            self.parts.append((item, times, values, 0.05 * spread))
        if issues:
            raise ModelError(issues)
        self.outputs = list(dict.fromkeys(item.variable for item in observations))
        self.observed = pd.DataFrame(rows, columns=["variable", "data", "time", "value"])
        ends = np.cumsum([0, *(len(values) for _, _, values, _ in self.parts)])
        self.blocks = [slice(int(a), int(b)) for a, b in itertools.pairwise(ends)]

    def residuals(self, times: np.ndarray, values: np.ndarray) -> np.ndarray:
        """Data points x runs; NaN for runs that fail."""
        found = []
        for item, when, seen, _ in self.parts:
            series = values[:, self.outputs.index(item.variable)]
            if item.error == "lognormal":
                series = np.where(series > 0, np.log(np.maximum(series, 1e-300)), np.nan)
            found.append(at_times(series, times, when) - seen[:, None])
        broken = ~np.isfinite(values).all(axis=(0, 1))
        return np.where(broken, np.nan, np.concatenate(found))

    def log_probability(self, rows: np.ndarray) -> np.ndarray:
        """For rows of residuals, up to a constant."""
        total = np.zeros(len(rows))
        for (item, _, seen, guess), block in zip(self.parts, self.blocks, strict=True):
            squares = (rows[:, block] ** 2).sum(axis=1)
            if item.sd is not None:
                total -= squares / (2 * item.sd**2)
            else:
                total -= (len(seen) + 1) / 2 * np.log1p(squares / guess**2)
        return np.where(np.isfinite(total), total, -np.inf)

    def weights(self, residual: np.ndarray) -> np.ndarray:
        """1 / sd of each error, at the most likely size of the errors that are not known."""
        found = np.empty(len(residual))
        for (item, _, seen, guess), block in zip(self.parts, self.blocks, strict=True):
            if item.sd is not None:
                found[block] = 1 / item.sd
            else:
                squares = float((residual[block] ** 2).sum())
                found[block] = math.sqrt((len(seen) + 1) / (guess**2 + squares))
        return found


class _Proposal:
    """A mixture of wide Student distributions, one per region of good parameters."""

    freedom = 5.0

    def __init__(self, centres: np.ndarray, covariances: np.ndarray, shares: np.ndarray) -> None:
        self.centres, self.shares = centres, shares / shares.sum()
        size = centres.shape[1]
        self.roots = np.linalg.cholesky(covariances + 1e-12 * np.eye(size))

    def draw(self, rng: np.random.Generator, count: int) -> np.ndarray:
        which = rng.choice(len(self.shares), size=count, p=self.shares)
        normal = rng.standard_normal((count, self.centres.shape[1]))
        stretch = np.sqrt(self.freedom / rng.chisquare(self.freedom, count))
        shift = np.einsum("nij,nj->ni", self.roots[which], normal)
        return np.asarray(self.centres[which] + stretch[:, None] * shift)

    def parts(self, z: np.ndarray) -> np.ndarray:
        """Logarithm of share times density: points x components."""
        size = z.shape[1]
        found = np.empty((len(z), len(self.shares)))
        for k, (centre, root, share) in enumerate(
            zip(self.centres, self.roots, self.shares, strict=True)
        ):
            away = np.linalg.solve(root, (z - centre).T)
            distance = (away**2).sum(axis=0)
            found[:, k] = (
                math.log(max(share, 1e-300))
                - np.log(np.diag(root)).sum()
                - (self.freedom + size) / 2 * np.log1p(distance / self.freedom)
            )
        return found

    def log_density(self, z: np.ndarray) -> np.ndarray:
        return np.asarray(special.logsumexp(self.parts(z), axis=1))

    def refit(self, draws: np.ndarray) -> _Proposal:
        """The same regions with the centres, spreads and shares seen in the draws."""
        size = draws.shape[1]
        owner = self.parts(draws).argmax(axis=1)
        kept = [k for k in range(len(self.shares)) if (owner == k).sum() > 2 * size + 2]
        if not kept:
            return self
        groups = [draws[owner == k] for k in kept]
        # Slightly wider than the draws: a proposal that is too narrow never sees its error.
        covariances = [1.2 * np.atleast_2d(np.cov(g, rowvar=False)) for g in groups]
        floor = 1e-9 * np.eye(size)
        return _Proposal(
            np.array([g.mean(axis=0) for g in groups]),
            np.array(covariances) + floor,
            np.array([len(g) for g in groups], dtype=float),
        )


def run_calibration(
    compiled: CompiledModel,
    spec: CalibrationSpec,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> CalibrationResult:
    """Draw parameters from their posterior distribution by Markov chain Monte Carlo.

    1. Many draws from the prior are evaluated. The best of each quarter starts a least-squares
       fit of its own, so that the groups below do not all depend on one good start.
    2. Four independent groups of walkers explore the posterior. Half of the moves add the
       difference of two walkers of the other half of the group (differential evolution), the
       others are drawn from a mixture of Student distributions around the good regions.
    3. The first half is discarded, and used only to improve that mixture.
    """
    check_constants(compiled, spec.parameters, "calibration.parameters")
    horizon = time or compiled.model.time
    prior, likelihood = _Prior(spec.parameters), _Likelihood(spec.observations, compiled, horizon)
    before = merge_constants(compiled, overrides)
    size = len(prior.names)
    rng = np.random.default_rng(spec.seed)
    # First, because the result compares with it: a model that cannot run says so at once.
    base = run(compiled, overrides, time=time, seed=seed, name="base", title="Base")

    steps = max(20, round(50 * math.sqrt(spec.samples / 4000)))
    walkers = 2 * max(size + 2, 4, round(spec.samples / (GROUPS * steps * 2)))
    steps = math.ceil(spec.samples / (GROUPS * walkers))
    warmup = max(40, steps // 2)
    pilot = max(64 * GROUPS, 32 * GROUPS * size)
    # Fits take about 15 rounds; this only shapes the progress bar.
    expected = pilot + 15 * GROUPS * (2 * size + 4) + GROUPS * walkers * (steps + warmup)
    evaluations = 0
    best_z, best_score = np.zeros(size), -math.inf

    def simulate(z: np.ndarray, part: Progress | None = None) -> np.ndarray:
        chosen = dict(zip(prior.names, prior.values(z).T, strict=True))
        samples = constant_samples(compiled, overrides, chosen)
        return evaluate(
            compiled, samples, likelihood.outputs, likelihood.residuals,
            time=time, seed=seed, progress=part,
        ).T  # fmt: skip

    def residuals(z: np.ndarray) -> np.ndarray:
        """Rows of residuals, followed by the coordinates: the residuals of the prior."""
        nonlocal evaluations, best_z, best_score
        done = evaluations

        def part(fraction: float) -> None:
            if progress is not None:
                progress(min(0.95, 0.95 * (done + fraction * len(z)) / expected))

        rows = simulate(z, part)
        evaluations += len(z)
        score = likelihood.log_probability(rows) + prior.log_density(prior.values(z))
        winner = int(np.argmax(np.where(np.isfinite(score), score, -np.inf)))
        if score[winner] > best_score:
            best_z, best_score = z[winner].copy(), float(score[winner])
        return np.hstack([rows, z])

    def log_posterior(rows: np.ndarray) -> np.ndarray:
        data, z = rows[:, :-size], rows[:, -size:]
        return np.asarray(likelihood.log_probability(data) - 0.5 * (z**2).sum(axis=1))

    def posterior(z: np.ndarray) -> np.ndarray:
        return log_posterior(residuals(z))

    # 1. Starts from the prior, then a fit for each group.
    unit = stats.qmc.LatinHypercube(d=size, rng=rng).random(pilot)
    first = special.ndtri(np.clip(unit, 1e-9, 1 - 1e-9))
    scores = posterior(first).reshape(GROUPS, -1)
    if not np.isfinite(scores).any():
        raise SimulationError("no draw from the priors gives a valid run: check their ranges")
    starts = first.reshape(GROUPS, -1, size)[np.arange(GROUPS), scores.argmax(axis=1)]
    starts[~np.isfinite(scores).any(axis=1)] = starts[int(scores.max(axis=1).argmax())]
    limit = np.full(size, 30.0)
    fits = least_squares(
        residuals, starts, -limit, limit, cost=lambda rows: -log_posterior(rows),
        weights=lambda row: np.append(likelihood.weights(row[:-size]), np.ones(size)),
    )  # fmt: skip
    centres, heights = fits.points, -fits.costs
    # A fit that ended far below the best one found a poor local optimum with next to no
    # probability. Its group starts from the best fit instead.
    signs, volumes = np.linalg.slogdet(fits.covariance)
    mass = heights + 0.5 * np.where(signs > 0, volumes, -np.inf)
    leader = int(np.argmax(mass))
    poor = ~(mass > mass[leader] - 12)
    centres[poor], fits.covariance[poor], mass[poor] = (
        centres[leader], fits.covariance[leader], mass[leader],
    )  # fmt: skip
    regions = _distinct(centres, fits.covariance)
    proposal = _Proposal(
        centres[regions], fits.covariance[regions], np.exp(mass[regions] - mass.max())
    )

    # 2. The walkers, groups x walkers x parameters, start around the fit of their group.
    state = np.stack(
        [
            _Proposal(centres[g][None], fits.covariance[g][None], np.ones(1)).draw(rng, walkers)
            for g in range(GROUPS)
        ]
    )
    level = posterior(state.reshape(-1, size)).reshape(GROUPS, walkers)
    for g in range(GROUPS):
        lost = ~np.isfinite(level[g])
        state[g, lost], level[g, lost] = centres[g], heights[leader if poor[g] else g]
    half = walkers // 2
    reach = 2.38 / math.sqrt(2 * size)
    group = np.arange(GROUPS)[:, None]
    draws = np.empty((warmup + steps, GROUPS, walkers, size))
    accepted = 0
    for step in range(warmup + steps):
        if step in (warmup // 2, warmup):
            recent = draws[step // 2 : step].reshape(-1, size)
            proposal = proposal.refit(recent)
        for moving, resting in ((slice(0, half), half), (slice(half, None), 0)):
            here, there = state[:, moving], state[:, resting : resting + half]
            a = rng.integers(half, size=(GROUPS, half))
            b = (a + rng.integers(1, half, size=a.shape)) % half
            scale = np.where(rng.random((GROUPS, half, 1)) < 0.1, 1.0, reach)
            jump = scale * (there[group, a] - there[group, b])
            wanted = here + jump * (1 + 1e-2 * rng.standard_normal(jump.shape))
            free = rng.random((GROUPS, half)) < 0.5
            wanted[free] = proposal.draw(rng, int(free.sum()))
            wanted = np.clip(wanted, -limit, limit)
            flat = wanted.reshape(-1, size)
            height = posterior(flat).reshape(GROUPS, half)
            ratio = height - level[:, moving]
            back = proposal.log_density(here.reshape(-1, size)) - proposal.log_density(flat)
            ratio += np.where(free, back.reshape(GROUPS, half), 0)
            yes = np.log(rng.random((GROUPS, half))) < ratio
            here[yes], level[:, moving][yes] = wanted[yes], height[yes]
            if step >= warmup:
                accepted += int(yes.sum())
        draws[step] = state
    kept = draws[warmup:]

    # 3. The point of highest density of the parameters themselves.
    spread = np.maximum(kept.reshape(-1, size).std(axis=0), 1e-9)
    origin = best_z.copy()

    def costs(u: np.ndarray) -> np.ndarray:
        z = origin + u * spread
        rows = residuals(z)[:, :-size]
        found = -likelihood.log_probability(rows) - prior.log_density(prior.values(z))
        return np.where(np.isfinite(found), found, np.inf)

    refine(
        costs, np.zeros(size), -best_score, (-limit - origin) / spread,
        (limit - origin) / spread, 0.5, rng, rounds=25,
    )  # fmt: skip

    flat = kept.reshape(-1, size)
    values = prior.values(flat)
    best = prior.values(best_z[None])[0]
    chains = values.reshape(kept.shape)
    rhat = np.array([split_rhat(chains[..., c]) for c in range(size)])
    ess = np.array([effective_size(chains[..., c]) for c in range(size)])
    table = pd.DataFrame(
        {
            "mean": values.mean(axis=0), "sd": values.std(axis=0, ddof=1),
            **{k: np.percentile(values, PERCENTILES[k], axis=0) for k in ("p05", "p50", "p95")},
            "best": best, "before": [before[n] for n in prior.names], "rhat": rhat, "ess": ess,
        },
        index=prior.names,
    )  # fmt: skip

    # A random order makes any part of the table a fair sample of the posterior.
    samples = pd.DataFrame(values[rng.permutation(len(values))], columns=prior.names)
    times, bands = _posterior_bands(compiled, samples, likelihood.outputs, overrides, time, seed)
    evaluations += min(len(samples), _BAND_DRAWS)
    fitted = {**(overrides or {}), **dict(zip(prior.names, best.tolist(), strict=True))}
    runs = [
        base,
        run(compiled, fitted, time=time, seed=seed, name="best", title="Best fit"),
    ]
    if progress is not None:
        progress(1.0)
    return CalibrationResult(
        spec, table, samples, accepted / (steps * GROUPS * walkers),
        bool((rhat < 1.05).all() and (ess > 200).all()), evaluations, times, bands,
        likelihood.observed, runs,
    )  # fmt: skip


def _distinct(centres: np.ndarray, covariances: np.ndarray) -> list[int]:
    """Indices of fits that did not end in the same place."""
    found: list[int] = []
    for index, centre in enumerate(centres):
        for other in found:
            gap = centre - centres[other]
            if gap @ np.linalg.pinv(covariances[other], hermitian=True) @ gap < 0.1:
                break
        else:
            found.append(index)
    return found


def _posterior_bands(
    compiled: CompiledModel,
    samples: pd.DataFrame,
    outputs: list[str],
    overrides: Mapping[str, float] | None,
    time: TimeSpec | None,
    seed: int | None,
) -> tuple[np.ndarray, dict[str, pd.DataFrame]]:
    chosen = {str(n): samples[n].to_numpy()[:_BAND_DRAWS] for n in samples}
    horizon = time or compiled.model.time
    times = horizon.saved_times
    full = constant_samples(compiled, overrides, chosen)
    bands = {}
    for name in outputs:
        values = evaluate(compiled, full, [name], lambda _, v: v[:, 0], time=time, seed=seed)
        values = values[:, np.isfinite(values).all(axis=0)]
        levels = np.percentile(values, list(PERCENTILES.values()), axis=1)
        table = dict(zip(PERCENTILES, levels, strict=True))
        bands[name] = pd.DataFrame(
            {**table, "mean": values.mean(axis=1)}, index=pd.Index(times, name="time")
        )
    return times, bands


def split_rhat(chains: np.ndarray) -> float:
    """Agreement between groups of walkers; 1 is perfect. ``chains``: steps x groups x walkers.

    The walkers of a group depend on each other, so the group is the unit of comparison (nested
    R-hat, Margossian et al. 2024). Halves of each group count as groups, which reveals a drift.
    Ranks make it robust to long tails, and folded ranks detect groups that differ in spread
    (Vehtari et al. 2021).
    """
    steps = len(chains) // 2
    if steps < 1 or np.ptp(chains) == 0:
        return 1000.0  # nothing moved: no evidence of convergence
    parts = np.concatenate([chains[:steps], chains[-steps:]], axis=1)

    def compare(x: np.ndarray) -> float:
        ranks = stats.rankdata(x).reshape(x.shape)
        z = special.ndtri((ranks - 0.375) / (x.size + 0.25))
        inside = z.var(axis=(0, 2)).mean()
        return math.sqrt(1 + z.mean(axis=(0, 2)).var(ddof=1) / inside) if inside > 0 else 1000.0

    return min(1000.0, max(compare(parts), compare(np.abs(parts - np.median(parts)))))


def effective_size(chains: np.ndarray) -> float:
    """Number of independent draws with the same information about the mean.

    It follows the mean of each group through the steps, because the walkers of a group are not
    independent of each other, and sums its autocorrelation as Geyer proposed.
    """
    steps = len(chains) // 2
    if steps < 4 or np.ptp(chains) == 0:
        return 1.0
    parts = np.concatenate([chains[:steps], chains[-steps:]], axis=1).mean(axis=2)
    centred = parts - parts.mean(axis=0)
    spectrum = np.fft.rfft(centred, n=2 * steps, axis=0)
    products = np.fft.irfft(np.abs(spectrum) ** 2, n=2 * steps, axis=0)[:steps].mean(axis=1)
    inside = products[0] / (steps - 1)
    total = products[0] / steps + parts.mean(axis=0).var(ddof=1)
    if total <= 0:
        return 1.0
    correlation = 1 - (inside - products / steps) / total
    correlation[0] = 1
    pairs = correlation[: steps // 2 * 2].reshape(-1, 2).sum(axis=1)
    stop = int(np.argmax(pairs < 0)) if (pairs < 0).any() else len(pairs)
    length = max(2 * float(np.minimum.accumulate(pairs[:stop]).sum()) - 1, 1 / math.log10(100))
    error = total * length / parts.size  # variance of the overall mean
    return float(np.clip(chains.var() / error, 1, chains.size))


# -- policies ------------------------------------------------------------------------------


@dataclass(slots=True)
class PolicyResult:
    """The set of best compromises: no goal improves without another getting worse."""

    spec: PolicySpec
    parameters: pd.DataFrame  # one row per policy of the front
    objectives: np.ndarray  # policies x objectives
    baseline: list[float]
    feasible: bool
    balanced: int
    evaluations: int
    futures: int
    runs: list[SimulationResult] = field(default_factory=list)  # base and balanced


def dominated_by(costs: np.ndarray, violation: np.ndarray) -> np.ndarray:
    """``[i, j]``: policy j is better than i, by the constraints first, then by the goals."""
    less = violation[None, :] < violation[:, None]
    same = violation[None, :] == violation[:, None]
    no_worse = (costs[None, :, :] <= costs[:, None, :]).all(axis=2)
    better = (costs[None, :, :] < costs[:, None, :]).any(axis=2)
    return np.asarray(less | (same & no_worse & better))


def sort_fronts(costs: np.ndarray, violation: np.ndarray) -> np.ndarray:
    """Rank of each policy: 0 for the front, 1 for the front without those, and so on."""
    worse = dominated_by(costs, violation)
    rank = np.full(len(costs), -1)
    counts = worse.sum(axis=1)
    level = 0
    while (rank < 0).any():
        front = (rank < 0) & (counts == 0)
        rank[front] = level
        counts -= worse[:, front].sum(axis=1)
        level += 1
    return rank


def crowding(costs: np.ndarray, rank: np.ndarray) -> np.ndarray:
    """Free space around each policy within its front; the ends count as infinite."""
    distance = np.zeros(len(costs))
    for level in range(int(rank.max()) + 1):
        members = np.flatnonzero(rank == level)
        for column in costs[members].T:
            order = np.argsort(column, kind="stable")
            ordered = column[order]
            # Policies that failed cost infinity and have no neighbours to measure.
            width = ordered[-1] - ordered[0] if np.isfinite(ordered).all() else 0.0
            distance[members[order[[0, -1]]]] = np.inf
            if len(members) > 2 and width > 0:
                distance[members[order[1:-1]]] += (ordered[2:] - ordered[:-2]) / width
    return distance


def _offspring(
    parents: np.ndarray, rank: np.ndarray, space: np.ndarray, rng: np.random.Generator
) -> np.ndarray:
    """Tournaments, simulated binary crossover and polynomial mutation in the unit cube."""
    count, size = parents.shape
    pairs = rng.integers(count, size=(2, 2 * ((count + 1) // 2)))
    first_wins = (rank[pairs[0]] < rank[pairs[1]]) | (
        (rank[pairs[0]] == rank[pairs[1]]) & (space[pairs[0]] >= space[pairs[1]])
    )
    chosen = parents[np.where(first_wins, pairs[0], pairs[1])]
    a, b = chosen[::2], chosen[1::2]
    u = rng.random(a.shape)
    spread = np.where(u <= 0.5, 2 * u, 1 / np.maximum(2 * (1 - u), 1e-12)) ** (1 / 16)
    cross = (rng.random((len(a), 1)) < 0.9) & (rng.random(a.shape) < (0.5 if size > 1 else 1))
    spread = np.where(cross, spread, 1)
    swap = rng.random(a.shape) < 0.5  # which child is near which parent
    one = 0.5 * ((1 + spread) * a + (1 - spread) * b)
    two = 0.5 * ((1 - spread) * a + (1 + spread) * b)
    children = np.concatenate([np.where(swap, one, two), np.where(swap, two, one)])[:count]
    u = rng.random(children.shape)
    push = np.where(u < 0.5, (2 * u) ** (1 / 21) - 1, 1 - (2 * (1 - u)) ** (1 / 21))
    children = children + np.where(rng.random(children.shape) < 1 / size, push, 0)
    return np.asarray(np.clip(children, 0, 1))


def _measure(values: np.ndarray, higher_is_better: bool, how: str) -> np.ndarray:
    """Judge policies x futures by their mean, worst case, or the value that 90% beat."""
    if how == "mean":
        return np.asarray(values.mean(axis=1))
    if how == "worst":
        return np.asarray(values.min(axis=1) if higher_is_better else values.max(axis=1))
    return np.asarray(np.percentile(values, 10 if higher_is_better else 90, axis=1))


def run_policy(
    compiled: CompiledModel,
    spec: PolicySpec,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> PolicyResult:
    """Search the best compromises between goals with NSGA-II (Deb et al. 2002).

    Every policy meets the same futures: the same draws of the uncertain constants and the same
    noise. A model with noise is judged over ``futures`` noise paths even if no constant is
    uncertain. A policy that fails in any future counts as worse than every policy that runs.
    """
    check_constants(compiled, spec.parameters, "policy.parameters")
    check_constants(compiled, spec.uncertain, "policy.uncertain")
    goals: list[Objective | Constraint] = [*spec.objectives, *spec.constraints]
    for index, goal in enumerate(goals):
        limit = index - len(spec.objectives)
        where = f"policy.constraints.{limit}" if limit >= 0 else f"policy.objectives.{index}"
        check_scalar(compiled, goal.variable, where)
    horizon = time or compiled.model.time
    futures = spec.futures if spec.uncertain or is_random(compiled) else 1
    work = (spec.population * (spec.generations + 1) + 1) * futures
    if work > MAX_SIMULATIONS or work * horizon.steps > MAX_STEPS:
        message = (
            f"{spec.population} policies x {spec.generations} generations x {futures} futures are "
            f"{work:,} simulations of {horizon.steps:,} steps, which is too much work: "
            "use fewer futures, generations or policies, or a larger time step"
        )
        raise ModelError([Issue("policy", message)])

    base = merge_constants(compiled, overrides)
    # First, because the result compares with it: a model that cannot run says so at once.
    original = run(compiled, overrides, time=time, seed=seed, name="base", title="Base")
    names_ = list(spec.parameters)
    low = np.array([b[0] for b in spec.parameters.values()])
    high = np.array([b[1] for b in spec.parameters.values()])
    uncertain: dict[str, np.ndarray] = {}
    if spec.uncertain:
        uncertain = draw_samples(
            SensitivitySpec(runs=futures, seed=spec.seed, parameters=spec.uncertain)
        )
    outputs = list(dict.fromkeys(goal.variable for goal in goals))
    signs = np.array([-1.0 if o.goal == "maximize" else 1.0 for o in spec.objectives])
    evaluations = 0

    def summarise(times: np.ndarray, values: np.ndarray) -> np.ndarray:
        found = [reduce_series(values[:, outputs.index(g.variable)], times, g.reduce)
                 for g in goals]  # fmt: skip
        return np.where(np.isfinite(values).all(axis=(0, 1)), np.array(found), np.nan)

    def judge(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Costs (policies x objectives, lower is better) and violation of the constraints."""
        nonlocal evaluations
        done = evaluations
        samples = {n: np.repeat(points[:, c], futures) for c, n in enumerate(names_)}
        samples.update({n: np.tile(v, len(points)) for n, v in uncertain.items()})

        def part(fraction: float) -> None:
            if progress is not None:
                progress(0.98 * (done + fraction * len(points) * futures) / work)

        values = evaluate(
            compiled, constant_samples(compiled, overrides, samples), outputs, summarise,
            time=time, seed=seed, progress=part, futures=futures,
        ).reshape(len(goals), len(points), futures)  # fmt: skip
        evaluations += len(points) * futures
        failed = np.isnan(values).any(axis=(0, 2))
        costs = np.empty((len(points), len(signs)))
        for column, objective in enumerate(spec.objectives):
            wanted = objective.goal == "maximize"
            costs[:, column] = signs[column] * _measure(values[column], wanted, spec.measure)
        violation = np.zeros(len(points))
        for limit, row in zip(spec.constraints, values[len(signs) :], strict=True):
            for bound, floor in ((limit.min, True), (limit.max, False)):
                if bound is not None:
                    level = _measure(row, floor, spec.measure)
                    excess = bound - level if floor else level - bound
                    violation += np.maximum(excess, 0) / (abs(bound) or 1.0)
        costs[failed], violation[failed] = np.inf, np.inf
        return costs, violation

    rng = np.random.default_rng(spec.seed)
    unit = stats.qmc.LatinHypercube(d=len(names_), rng=rng).random(spec.population)
    today = np.array([base[n] for n in names_])
    if ((today >= low) & (today <= high)).all():
        unit[0] = (today - low) / (high - low)  # never return something worse than today
    baseline = judge(today[None])[0][0] * signs
    costs, violation = judge(low + unit * (high - low))
    rank = sort_fronts(costs, violation)
    space = crowding(costs, rank)
    for _ in range(spec.generations):
        children = _offspring(unit, rank, space, rng)
        new_costs, new_violation = judge(low + children * (high - low))
        unit = np.concatenate([unit, children])
        costs = np.concatenate([costs, new_costs])
        violation = np.concatenate([violation, new_violation])
        # Copies would crowd out other compromises.
        _, first = np.unique(unit, axis=0, return_index=True)
        first.sort()
        if len(first) >= spec.population:
            unit, costs, violation = unit[first], costs[first], violation[first]
        rank = sort_fronts(costs, violation)
        space = crowding(costs, rank)
        order = np.lexsort((-space, rank))[: spec.population]
        unit, costs, violation = unit[order], costs[order], violation[order]
        rank, space = rank[order], space[order]
    if not np.isfinite(violation).any():
        raise SimulationError("no policy within the bounds produces valid runs in all futures")

    front = np.flatnonzero(rank == 0)
    _, first = np.unique(costs[front], axis=0, return_index=True)
    front = front[first]  # sorted by the first objective, without repeated outcomes
    costs, points = costs[front], low + unit[front] * (high - low)
    balanced = _nearest_to_ideal(costs)
    middle = dict(zip(names_, points[balanced].tolist(), strict=True))
    runs = [
        original,
        run(
            compiled, {**(overrides or {}), **middle},
            time=time, seed=seed, name="balanced", title="Balanced",
        ),
    ]  # fmt: skip
    if progress is not None:
        progress(1.0)
    return PolicyResult(
        spec, pd.DataFrame(points, columns=names_), costs * signs, baseline.tolist(),
        bool(violation[front].max() == 0), balanced, evaluations, futures, runs,
    )  # fmt: skip


def _nearest_to_ideal(costs: np.ndarray) -> int:
    """The policy closest to the best value of every goal, each scaled to the front's range."""
    best, width = costs.min(axis=0), np.ptp(costs, axis=0)
    scaled = (costs - best) / np.where(width > 0, width, 1)
    return int(np.argmin((scaled**2).sum(axis=1)))


# -- tests ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    title: str
    automatic: bool
    passed: bool
    message: str = ""
    time: float | None = None  # of the first violation


@dataclass(slots=True)
class TestReport:
    __test__: ClassVar[bool] = False  # not a test class of pytest

    tests: list[CheckResult]
    times: np.ndarray

    @property
    def passed(self) -> int:
        return sum(t.passed for t in self.tests)

    @property
    def failed(self) -> int:
        return len(self.tests) - self.passed


class _CheckEmitter(Emitter):
    """Comparisons allow for rounding: 1e-9 of the largest value that either side takes."""

    def __call__(self, node: ast.expr) -> str:
        if isinstance(node, ast.Compare):
            sides = [self(side) for side in (node.left, *node.comparators)]
            parts = [
                f"{type(op).__name__}_({a}, {b})"
                for a, op, b in zip(sides, node.ops, sides[1:], strict=False)
            ]
            return parts[0] if len(parts) == 1 else f"and_({', '.join(parts)})"
        return Emitter.__call__(self, node)


def _tolerance(a: Any, b: Any) -> Any:
    return 1e-9 * np.maximum(np.abs(a).max(axis=0), np.abs(b).max(axis=0))


_COMPARISONS: dict[str, Callable[[Any, Any], Any]] = {
    "Lt_": lambda a, b: (a < b) * 1.0,
    "Gt_": lambda a, b: (a > b) * 1.0,
    "LtE_": lambda a, b: (a <= b + _tolerance(a, b)) * 1.0,
    "GtE_": lambda a, b: (a >= b - _tolerance(a, b)) * 1.0,
    "Eq_": lambda a, b: (np.abs(a - b) <= _tolerance(a, b)) * 1.0,
    "NotEq_": lambda a, b: (np.abs(a - b) > _tolerance(a, b)) * 1.0,
}


@dataclass(slots=True)
class _Check:
    """The statement of one test, for one element when it names a dimension."""

    element: str
    evaluate: Callable[[Mapping[str, np.ndarray], TimeSpec], np.ndarray]
    uses: list[str]


def compile_check(compiled: CompiledModel, text: str, where: str) -> list[_Check]:
    """Turn a statement into functions of saved values, one per element of its dimensions."""
    model = compiled.model
    issues: list[Issue] = []
    try:
        tree = parse(text)
    except ExpressionError as error:
        raise ModelError([Issue(where, str(error))]) from error
    for call in calls(tree):
        name = function_name(call)
        if name in STATEFUL:
            text = f"{name} cannot be used in a test: define an auxiliary and test that"
            issues.append(Issue(where, text))
        elif name in model.lookups or name in REDUCTIONS:
            if len(call.args) != 1:
                issues.append(Issue(where, f"{name} takes 1 argument"))
        elif name not in FUNCTIONS:
            issues.append(Issue(where, f"unknown function or lookup '{name}'"))
        elif not FUNCTIONS[name][0] <= len(call.args) <= FUNCTIONS[name][1]:
            issues.append(Issue(where, f"wrong number of arguments for {name}"))
    known = {n.split("[", 1)[0] for n in compiled.outputs} | set(model.constants)
    for name in dict.fromkeys(names(tree)):
        if name not in known and name not in BUILTINS:
            issues.append(Issue(where, f"unknown variable '{name}'"))
    if issues:
        raise ModelError(issues)

    free = [d for d in model.dimensions if d in _subscripts(tree)]
    checks = []
    for elements in itertools.product(*(model.dimensions[d] for d in free)):
        try:
            scalar = expand(
                tree, compiled.dims_of, model.dimensions, dict(zip(free, elements, strict=True))
            )
        except ExpressionError as error:
            raise ModelError([Issue(where, str(error))]) from error
        checks.append(_emit_check(compiled, scalar, ", ".join(elements)))
    return checks


def _subscripts(tree: ast.expr) -> set[str]:
    """Names between brackets."""
    return {
        n.id
        for sub in ast.walk(tree) if isinstance(sub, ast.Subscript)
        for n in ast.walk(sub.slice) if isinstance(n, ast.Name)
    }  # fmt: skip


def _emit_check(compiled: CompiledModel, tree: ast.expr, element: str) -> _Check:
    uses = [n for n in dict.fromkeys(names(tree)) if n not in BUILTINS]
    places = {n: f"v{i}" for i, n in enumerate(uses)}
    tables = {name: f"table_{name}" for name in compiled.model.lookups}
    emit = _CheckEmitter(True, lambda n: BUILTINS.get(n) or places[n], tables)
    space: dict[str, Any] = {"__builtins__": {}, **VECTOR, **_COMPARISONS}
    for name, lookup in compiled.model.lookups.items():
        xs, ys = zip(*lookup.points, strict=True)
        space[f"table_{name}"] = make_table(xs, ys, lookup.mode, True)
    code = compile(emit(tree), "<stockflow test>", "eval")

    def evaluate_check(values: Mapping[str, np.ndarray], time: TimeSpec) -> np.ndarray:
        dt = np.float64(time.step)
        t = time.saved_times
        clock = {"t": t, "th": t + 0.5 * dt, "dt": dt, "t0": time.start, "t1": time.stop}
        given = {places[n]: values[n] for n in uses}
        with np.errstate(all="ignore"):
            found = eval(code, space, {**clock, **given})
        holds = np.broadcast_to(np.asarray(found, dtype=float), t.shape)
        return np.asarray(np.isfinite(holds) & (holds != 0))

    return _Check(element, evaluate_check, uses)


def _number(value: float) -> str:
    return f"{value:.6g}"


def run_tests(
    compiled: CompiledModel,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> TestReport:
    """Run the tests of the model and automatic ones that every sound model should pass."""
    model = compiled.model
    horizon = time or model.time
    if horizon.save_step is None:
        horizon = horizon.model_copy(update={"save_step": horizon.step})
    merge_constants(compiled, overrides)
    checks = {}
    for name, test in model.tests.items():
        where = f"tests.{name}"
        if test.scenario not in (None, "base", *model.scenarios):
            raise ModelError([Issue(where, f"unknown scenario '{test.scenario}'")])
        check_constants(compiled, test.set, where)
        checks[name] = compile_check(compiled, test.check, where)
    session = _Session(compiled, dict(overrides or {}), horizon, seed, progress)
    found = [session.own(name, test, checks[name]) for name, test in model.tests.items()]
    session.share = 0.3 if found else 0.0
    found += session.automatic()
    if progress is not None:
        progress(1.0)
    return TestReport(found, horizon.saved_times)


_COUNTABLE = {
    "agent", "adopter", "animal", "apple", "bacterium", "bacteria", "bed", "bird", "book", "box",
    "bug", "building", "capita", "car", "case", "cell", "child", "children", "chip", "citizen",
    "client", "company", "customer", "device", "doctor", "employee", "engineer", "factory",
    "family", "firm", "fish", "head", "home", "house", "household", "individual", "infected",
    "item", "job", "machine", "man", "men", "member", "molecule", "nurse", "order", "organism",
    "part", "passenger", "patient", "people", "person", "persons", "piece", "plane", "plant",
    "predator", "prey", "product", "project", "rabbit", "fox", "foxe", "resident", "ship",
    "species", "student", "subscriber", "task", "teacher", "ticket", "tree", "truck", "unit",
    "user", "vehicle", "visitor", "widget", "women", "woman", "worker",
}  # fmt: skip


def _countable(unit: str) -> bool:
    """Whether a quantity in this unit is a number of things, such as ``people``."""
    parsed = parse_unit(unit)
    if parsed is None or len(parsed.powers) != 1:
        return False
    name, power = parsed.powers[0]
    return power == 1 and name in _COUNTABLE


class _Session:
    """Runs the tests of one model."""

    def __init__(
        self,
        compiled: CompiledModel,
        overrides: dict[str, float],
        time: TimeSpec,
        seed: int | None,
        progress: Progress | None,
    ) -> None:
        self.compiled, self.overrides, self.time = compiled, overrides, time
        self.seed, self.progress = seed, progress
        self.share = 0.0
        self.cache: dict[tuple[tuple[str, float], ...], SimulationResult | SimulationError] = {}

    def simulate(self, changes: Mapping[str, float]) -> SimulationResult | SimulationError:
        """One run; a failure is a result here, with its explanation."""
        values = {**self.overrides, **changes}
        key = tuple(sorted(values.items()))
        if key not in self.cache:
            try:
                self.cache[key] = run(self.compiled, values, time=self.time, seed=self.seed)
            except SimulationError as error:
                self.cache[key] = error
        return self.cache[key]

    # -- tests of the model ------------------------------------------------------------

    def own(self, name: str, test: ModelTest, checks: list[_Check]) -> CheckResult:
        title = test.title or name.replace("_", " ").capitalize()
        scenario = self.compiled.model.scenarios.get(test.scenario or "")
        # Overrides apply to every run, but a test that sets a constant is about that value.
        changes = {**(scenario.set if scenario else {}), **self.overrides, **test.set}
        result = self.simulate(changes)
        if isinstance(result, SimulationError):
            return CheckResult(name, title, False, False, str(result))
        constants = result.parameters
        frame = result.frame
        t = frame.index.to_numpy(dtype=float)
        slack = 1e-6 * self.time.step
        first = -math.inf if test.from_ is None else test.from_ - slack
        last = math.inf if test.to is None else test.to + slack
        window = (t >= first) & (t <= last)
        if not window.any():
            message = "no saved time lies between 'from' and 'to'"
            return CheckResult(name, title, False, False, message)
        for check in checks:
            values = {
                n: frame[n].to_numpy() if n in frame else np.full(len(t), constants[n])
                for n in check.uses
            }
            wrong = window & ~check.evaluate(values, self.time)
            if wrong.any():
                row = int(wrong.argmax())
                seen = ", ".join(f"{n} = {_number(values[n][row])}" for n in check.uses[:4])
                about = f" for {check.element}" if check.element else ""
                message = f"not true{about} at time {t[row]:g}" + (f": {seen}" if seen else "")
                return CheckResult(name, title, False, False, message, float(t[row]))
        return CheckResult(name, title, False, True)

    # -- automatic tests ---------------------------------------------------------------

    def automatic(self) -> list[CheckResult]:
        model = self.compiled.model
        base = self.simulate({})
        if isinstance(base, SimulationError):
            # Everything else would repeat the same message.
            return [CheckResult("auto_runs", "The model runs", True, False, str(base))]
        found = [CheckResult("auto_runs", "The model runs", True, True)]
        if any(item.unit for _, item in model.variables().values()):
            issues = check_units(model)
            message = "; ".join(map(str, issues[:3]))
            if len(issues) > 3:
                message += f"; and {len(issues) - 3} more"
            found.append(CheckResult("auto_units", "Units agree", True, not issues, message))
        runs = {f"scenario '{n}'": s.set for n, s in model.scenarios.items()}
        extremes = {
            f"{name}{element} = {_number(value)}": {f"{name}{element}": value}
            for name, constant in model.constants.items() if constant.range
            for element in self._elements(name)
            for value in constant.range[:2]
        }  # fmt: skip
        zeros = {k: {n: 0.0} for n in self._can_be_zero() if (k := f"{n} = 0") not in extremes}
        conditions = {"the base run": {}, **runs, **extremes, **zeros}
        broken, negative = self._survey(list(conditions.values()))
        keys = list(conditions)

        def finite(name: str, title: str, chosen: Iterable[str], skip_start: bool = False) -> None:
            bad = [k for k in chosen if math.isfinite(broken[keys.index(k)])]
            if skip_start:
                # A model that cannot even start with a zero does not give it a meaning.
                bad = [k for k in bad if broken[keys.index(k)] > self.time.start]
            message, when = "", None
            if bad:
                shown = []
                for key in bad[:3]:
                    result = self.simulate(conditions[key])
                    text = str(result) if isinstance(result, SimulationError) else "it fails"
                    shown.append(f"with {key}: {text}")
                message = "; ".join(shown)
                if len(bad) > 3:
                    message += f"; and {len(bad) - 3} more: {', '.join(bad[3:13])}"
                when = min(float(broken[keys.index(k)]) for k in bad)
            found.append(CheckResult(name, title, True, not bad, message, when))

        if runs:
            finite("auto_scenarios", "Every scenario runs", runs)
        if extremes:
            finite("auto_ranges", "Finite at both ends of every range", extremes)
        if zeros:
            finite("auto_zeros", "Finite when a constant is zero", zeros, skip_start=True)
        stocks = self._positive_stocks()
        if stocks:
            # Zero is not always meant to be possible, so those conditions do not count here.
            chosen = [k for k in keys if k not in zeros]
            pairs = zip(negative, chosen, strict=False)  # the zeros come last
            worst = [(low, key) for low, key in pairs if low is not None]
            message, when = "", None
            if worst:
                (when, stock, value), key = min(worst, key=lambda w: w[0][0])
                message = f"'{stock}' is {_number(value)} at time {when:g} with {key}"
                if len(worst) > 1:
                    message += f"; also in {len(worst) - 1} other runs"
            found.append(
                CheckResult(
                    "auto_non_negative", "Countable stocks stay at or above zero", True,
                    not worst, message, when,
                )
            )  # fmt: skip
        if (halved := self._halving(base)) is not None:
            found.append(halved)
        return found

    def _elements(self, name: str) -> list[str]:
        dims = self.compiled.dims_of.get(name, [])
        combos = itertools.product(*(self.compiled.model.dimensions[d] for d in dims))
        return [flat_id("", c) for c in combos]

    def _positive_stocks(self) -> list[str]:
        nodes, stocks = self.compiled.nodes, self.compiled.model.stocks
        return [
            i for i in self.compiled.outputs
            if nodes[i].kind == "stock"
            and (nodes[i].non_negative or _countable(stocks[i.split("[", 1)[0]].unit))
        ]  # fmt: skip

    def _survey(
        self, conditions: list[Mapping[str, float]]
    ) -> tuple[np.ndarray, list[tuple[float, str, float] | None]]:
        """Per condition: when a value first stops being finite (never: infinity), and the first
        negative countable stock as (time, name, value)."""
        compiled = self.compiled
        base = merge_constants(compiled, self.overrides)
        varied = {n for c in conditions for n in c} | set(self.overrides)
        varied = varied or set(itertools.islice(base, 1))
        if not varied:  # a model without constants has only one condition
            count = len(conditions)
            return np.full(count, np.inf), [self._negative(self.simulate({}))] * count
        samples = {n: np.array([{**base, **c}[n] for c in conditions], dtype=float) for n in varied}
        outputs = compiled.outputs
        stocks = self._positive_stocks()
        rows = [outputs.index(s) for s in stocks]

        def summarise(times: np.ndarray, values: np.ndarray) -> np.ndarray:
            bad = ~np.isfinite(values).all(axis=1)
            when = np.where(bad.any(axis=0), times[bad.argmax(axis=0)], np.inf)
            found = [when]
            if stocks:
                watched = values[:, rows]
                below = watched < -1e-9 * np.nan_to_num(np.abs(watched)).max(axis=0)
                # Without this, a run that fails later would hide its negative stock.
                step = np.where(below.any(axis=1), 1, 0).argmax(axis=0)
                any_ = below.any(axis=(0, 1))
                which = below[step, :, np.arange(values.shape[2])].argmax(axis=1)
                value = watched[step, which, np.arange(values.shape[2])]
                found += [np.where(any_, times[step], np.nan), which.astype(float), value]
            return np.array(found)

        def part(fraction: float) -> None:
            if self.progress is not None:
                self.progress(self.share + (0.9 - self.share) * fraction)

        found = evaluate(
            compiled, samples, outputs, summarise, time=self.time, seed=self.seed, progress=part
        )
        if not stocks:
            return found[0], [None] * len(conditions)
        negative = [
            None if math.isnan(when) else (float(when), stocks[int(which)], float(value))
            for when, which, value in found[1:].T
        ]
        return found[0], negative

    def _negative(
        self, result: SimulationResult | SimulationError
    ) -> tuple[float, str, float] | None:
        if isinstance(result, SimulationError):
            return None
        for name in self._positive_stocks():
            column = result.frame[name]
            low = column < -1e-9 * column.abs().max()
            if low.any():
                when = low.idxmax()
                return float(when), name, float(column[when])
        return None

    def _can_be_zero(self) -> list[str]:
        """Constants for which zero should be harmless.

        Not those with a range that excludes zero, nor those that a formula divides by or takes
        the logarithm of, directly or through other quantities that never change.
        """
        compiled = self.compiled
        nodes = compiled.nodes
        divisors: set[str] = set()
        for node in nodes.values():
            for tree in (node.equation, node.start, node.delay, node.condition):
                if tree is None:
                    continue
                for part in ast.walk(tree):
                    if isinstance(part, ast.BinOp) and isinstance(part.op, (ast.Div, ast.Mod)):
                        divisors |= set(names(part.right))
                    elif isinstance(part, ast.BinOp) and isinstance(part.op, ast.Pow):
                        divisors |= set(names(part.left))
                    elif isinstance(part, ast.Call) and function_name(part) in ("ln", "log10"):
                        divisors |= set(names(part))
            if node.delay is not None:
                divisors |= set(names(node.delay))
        pending = list(divisors)
        while pending:
            node = nodes.get(pending.pop())  # type: ignore[assignment]
            if node is not None and node.id in compiled.static:
                new = (node.inputs() | node.start_inputs()) - divisors
                divisors |= new
                pending.extend(new)
        found = []
        for name, value in merge_constants(compiled, self.overrides).items():
            limits = compiled.model.constants[name.split("[", 1)[0]].range
            allowed = limits is None or limits[0] <= 0 <= limits[1]
            if value != 0 and allowed and name not in divisors:
                found.append(name)
        return found

    def _halving(self, base: SimulationResult) -> CheckResult | None:
        """Whether the time step is small enough. Not for noise, whose draws follow the step."""
        compiled, time = self.compiled, self.time
        stocks = [i for i in compiled.outputs if compiled.nodes[i].kind == "stock"]
        if not stocks or is_random(compiled):
            return None
        try:
            fine = TimeSpec.model_validate({**time.model_dump(), "step": time.step / 2})
        except ValueError:  # too many steps
            return None
        title = "Halving the time step changes stocks by less than 1%"

        def part(fraction: float) -> None:
            if self.progress is not None:
                self.progress(0.9 + 0.1 * fraction)

        try:
            other = run(compiled, self.overrides, time=fine, seed=self.seed, progress=part)
        except SimulationError as error:
            return CheckResult("auto_step", title, True, False, f"with half the step: {error}")
        # Flows may jump, and then differ at the moment of the jump whatever the step.
        coarse, precise = base.frame[stocks].to_numpy(), other.frame[stocks].to_numpy()
        scale = np.maximum(np.abs(precise).max(axis=0), 1e-12)
        change = np.abs(coarse - precise) / scale
        worst = np.unravel_index(int(change.argmax()), change.shape)
        if change[worst] < 0.01:
            return CheckResult("auto_step", title, True, True)
        message = (
            f"'{stocks[int(worst[1])]}' changes by {100 * change[worst]:.2g}% of its maximum: "
            f"use a step below {time.step:g}" + (" or method rk4" if time.method == "euler" else "")
        )
        when = float(base.frame.index[int((change >= 0.01).any(axis=1).argmax())])
        return CheckResult("auto_step", title, True, False, message, when)
