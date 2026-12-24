"""What is it worth to know an uncertain constant before choosing between scenarios?

Every option meets the same futures. The value of perfect information on one constant comes from
a regression of the objective on that constant (Strong, Oakley and Brennan 2014).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import interpolate

from .analysis import (
    check_constants,
    check_scalar,
    constant_samples,
    draw_samples,
    evaluate,
    reduce_series,
)
from .compiler import CompiledModel
from .discovery import check_work
from .errors import Issue, ModelError, SimulationError
from .schema import InformationSpec, SensitivitySpec, TimeSpec
from .simulate import Progress, merge_constants

_KNOTS = 12
_DRAWS = 1000  # of the coefficients, for the intervals
_GRID = 400  # values of a constant at which these draws are compared
_CURVE = 41  # points of a curve in the result
_MIN_RUNS = 30


@dataclass(frozen=True, slots=True)
class Value:
    """Value of knowing one constant, in the unit of the objective, with its 95% interval."""

    value: float
    low: float
    high: float


@dataclass(slots=True)
class InformationResult:
    spec: InformationSpec
    parameters: pd.DataFrame  # one row per future in which every option ran
    objectives: pd.DataFrame  # the same rows, one column per option
    chosen: str
    perfect: float
    values: dict[str, Value]
    curves: dict[str, pd.DataFrame]  # constant -> index: its value, columns: options
    runs: int
    failed_runs: int
    times: np.ndarray


def run_information(
    compiled: CompiledModel,
    spec: InformationSpec,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> InformationResult:
    """Simulate every option in the same futures and value the knowledge of each constant.

    A scenario goes before ``overrides``, because it is what the choice is about. A future in
    which any option fails is left out for all of them.
    """
    time = time or compiled.model.time
    check_constants(compiled, spec.uncertain, "information.uncertain")
    goal = spec.objective
    check_scalar(compiled, goal.variable, "information.objective")
    scenarios = compiled.model.scenarios
    issues, plans = [], []
    for name in spec.options:
        if name != "base" and name not in scenarios:
            issues.append(Issue("information.options", f"unknown scenario '{name}'"))
            continue
        chosen = {} if name == "base" else dict(scenarios[name].set)
        if shared := chosen.keys() & spec.uncertain.keys():
            message = f"'{name}' fixes the uncertain {', '.join(sorted(shared))}"
            issues.append(Issue("information.options", message))
        plans.append({**(overrides or {}), **chosen})
    if issues:
        raise ModelError(issues)
    check_work(spec.runs * len(plans), time, "information.runs")
    for plan in plans:
        merge_constants(compiled, plan)
    sampled = draw_samples(
        SensitivitySpec(runs=spec.runs, seed=spec.seed, parameters=spec.uncertain)
    )

    def summarise(times: np.ndarray, values: np.ndarray) -> np.ndarray:
        found = reduce_series(values[:, 0], times, goal.reduce)
        return np.where(np.isfinite(values).all(axis=(0, 1)), found, np.nan)

    columns = []
    for index, plan in enumerate(plans):

        def part(fraction: float, index: int = index) -> None:
            if progress is not None:
                progress(0.95 * (index + fraction) / len(plans))

        columns.append(
            evaluate(
                compiled, constant_samples(compiled, plan, sampled), [goal.variable], summarise,
                time=time, seed=seed, progress=part, futures=None,
            )
        )  # fmt: skip
    table = np.column_stack(columns)
    good = np.isfinite(table).all(axis=1)
    if good.sum() < _MIN_RUNS:
        raise SimulationError(
            f"all options run in only {int(good.sum())} of {spec.runs} futures: check the ranges "
            "of the uncertain constants"
        )
    table = table[good]
    known = pd.DataFrame({name: values[good] for name, values in sampled.items()})
    sign = -1.0 if goal.goal == "minimize" else 1.0
    best = int(np.argmax(sign * table.mean(axis=0)))
    perfect = value_of_everything(sign * table)
    rng = np.random.default_rng([spec.seed, 1])
    values, curves = {}, {}
    for number, name in enumerate(spec.uncertain):
        x = known[name].to_numpy()
        values[name] = value_of_one(x, sign * table, rng)
        curves[name] = _curve(x, table, spec.options)
        if progress is not None:
            progress(0.95 + 0.05 * (number + 1) / known.shape[1])
    return InformationResult(
        spec, known, pd.DataFrame(table, columns=spec.options), spec.options[best], perfect,
        values, curves, spec.runs, int((~good).sum()),
        time.saved_times,
    )  # fmt: skip


def value_of_everything(benefits: np.ndarray) -> float:
    """Expected value of perfect information. ``benefits``: futures x options, higher is better."""
    return max(0.0, float(benefits.max(axis=1).mean() - benefits.mean(axis=0).max()))


def value_of_one(x: np.ndarray, benefits: np.ndarray, rng: np.random.Generator) -> Value:
    """Expected value of knowing only ``x`` before choosing.

    A smooth curve estimates how the advantage of each option over the best one depends on
    ``x``. The value is the mean advantage of switching wherever a curve is above zero. The
    interval comes from draws of curves that agree with the data.
    """
    best = int(np.argmax(benefits.mean(axis=0)))
    others = [c for c in range(benefits.shape[1]) if c != best]
    advantage = benefits[:, others] - benefits[:, [best]]
    limit = value_of_everything(benefits)
    if limit == 0 or np.ptp(x) == 0:
        return Value(0.0, 0.0, 0.0)
    smooth = _Smooth(x)
    fits = [smooth.fit(column) for column in advantage.T]
    coefficients = np.column_stack([fit.coefficients for fit in fits])

    def gain(curves: np.ndarray) -> np.ndarray:
        """Rows are futures; the last axis holds the options other than the best one."""
        informed = np.maximum(curves.max(axis=-1), 0).mean(axis=0)
        return np.asarray(informed - np.maximum(curves.mean(axis=0).max(axis=-1), 0))

    fitted = smooth.basis @ coefficients
    value = float(gain(fitted))
    # The options share futures, so the errors of their curves are correlated.
    residuals = advantage - fitted
    freedom = max(1.0, len(x) - max(fit.freedom for fit in fits))
    covariance = residuals.T @ residuals / freedom
    size = len(others)
    root = np.linalg.cholesky(covariance + 1e-12 * np.trace(covariance) * np.eye(size) + 1e-300)
    normal = rng.standard_normal((_DRAWS, smooth.basis.shape[1], size)) @ root.T
    spread = np.column_stack([np.sqrt(fit.shrink) for fit in fits])
    rows = np.argsort(x)[np.linspace(0, len(x) - 1, min(_GRID, len(x))).round().astype(int)]
    curves = np.einsum("rk,dko->rdo", smooth.basis[rows], coefficients + spread * normal)
    # Errors can only add to a maximum, so draws lie too high; their spread is what they tell.
    # The other part comes from the values of ``x`` themselves, which are one per stratum of a
    # Latin hypercube: neighbours tell how much a mean over them can be wrong.
    steps = np.diff(np.maximum(fitted.max(axis=1), 0)[np.argsort(x)])
    strata = float((steps**2).sum()) / 2 / len(x) ** 2
    error = 1.96 * float(np.sqrt(gain(curves).var() + strata))
    value = min(max(value, 0.0), limit)
    return Value(value, max(value - error, 0.0), min(value + error, limit))


def _curve(x: np.ndarray, table: np.ndarray, options: list[str]) -> pd.DataFrame:
    """The expected objective of every option, by the value of one constant."""
    smooth = _Smooth(x)
    low, high = np.percentile(x, [1, 99]).tolist()
    grid = np.linspace(low, high, _CURVE)
    basis = smooth.at(grid)
    found = {
        name: basis @ smooth.fit(column).coefficients
        for name, column in zip(options, table.T, strict=True)
    }
    return pd.DataFrame(found, index=pd.Index(grid, name="x"))


@dataclass(frozen=True, slots=True)
class _Fit:
    coefficients: np.ndarray
    shrink: np.ndarray  # variance of each coefficient, relative to that of the residuals
    freedom: float


class _Smooth:
    """Natural cubic splines with a penalty on curvature, chosen by cross-validation.

    The basis is orthonormal over the data and diagonal in the penalty (Demmler and Reinsch),
    so that every amount of smoothing costs only a division.
    """

    def __init__(self, x: np.ndarray) -> None:
        self.centre, self.scale = float(x.mean()), float(x.std()) or 1.0
        z = (x - self.centre) / self.scale
        knots = np.unique(np.quantile(z, np.linspace(0, 1, _KNOTS)))
        self.flat = len(knots) < 4
        if self.flat:
            self.turn = np.ones((1, 1))
            self.basis = np.ones((len(x), 1)) / np.sqrt(len(x))
            self.rough = np.zeros(1)
            self.count = len(x)
            return
        self.spline = interpolate.CubicSpline(knots, np.eye(len(knots)), bc_type="natural")
        # The second derivative is linear between knots, so its square integrates exactly.
        bend, width = self.spline(knots, 2), np.diff(knots)
        weight = np.zeros((len(knots), len(knots)))
        index = np.arange(len(width))
        weight[index, index] += width / 3
        weight[index + 1, index + 1] += width / 3
        weight[index, index + 1] = weight[index + 1, index] = width / 6
        orthogonal, triangle = np.linalg.qr(self.spline(z))
        inverse = np.linalg.inv(triangle)
        rough, turn = np.linalg.eigh(inverse.T @ (bend.T @ weight @ bend) @ inverse)
        self.rough = np.maximum(rough, 0)
        self.rough[:2] = 0  # constants and straight lines are free
        self.turn = inverse @ turn
        self.basis = orthogonal @ turn

    def at(self, x: np.ndarray) -> np.ndarray:
        if self.flat:
            return np.full((len(x), 1), self.count**-0.5)
        design: np.ndarray = self.spline((x - self.centre) / self.scale)
        return np.asarray(design @ self.turn)

    def fit(self, y: np.ndarray) -> _Fit:
        raw = self.basis.T @ y
        outside = max(float(y @ y - raw @ raw), 0.0)
        largest = float(self.rough.max()) or 1.0
        shrink = 1 / (1 + np.outer(np.logspace(-6, 8, 60) / largest, self.rough))
        rest = outside + (((1 - shrink) * raw) ** 2).sum(axis=1)
        freedom = shrink.sum(axis=1)
        # A factor above 1 guards against curves that follow the noise (Kim and Gu 2004).
        score = rest / np.maximum(len(y) - 1.4 * freedom, 1.0) ** 2
        best = int(np.argmin(score))
        return _Fit(shrink[best] * raw, shrink[best], float(freedom[best]))
