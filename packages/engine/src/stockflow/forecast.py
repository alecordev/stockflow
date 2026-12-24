"""Would the model have predicted the data? Calibrate on the early part and score the rest.

For each cutoff the measurements after it are removed from the model before anything else
happens, so that they cannot reach the calibration in any way.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import special

from .analysis import PERCENTILES, at_times, constant_samples, evaluate, is_random
from .compiler import CompiledModel, Node, compile_model
from .dates import labels, parse_date, to_time
from .decisions import CalibrationResult, _Likelihood, run_calibration
from .errors import Issue, ModelError, SimulationError
from .expressions import names
from .schema import CalibrationSpec, ForecastSpec, TimeSpec
from .simulate import MAX_VALUES, Progress, check_size

_DRAWS = 1000  # parameter sets drawn from the posterior
_ERRORS = 10  # measurement errors for each of them
_MIN_DRAWS = 100


@dataclass(frozen=True, slots=True)
class Score:
    """How far predictions were from measurements. ``skill`` is None if it is not defined."""

    points: int
    rmse: float
    mae: float
    bias: float  # mean of prediction minus measurement
    crps: float
    coverage_50: float
    coverage_90: float
    naive_rmse: float
    skill: float | None


@dataclass(slots=True)
class VariableForecast:
    """One observed variable, predicted from one cutoff."""

    variable: str
    data: str
    bands: pd.DataFrame  # index time; p05..p95, mean; with the measurement error
    points: pd.DataFrame  # time, value, seen
    score: Score | None


@dataclass(slots=True)
class ForecastCheck:
    cutoff: float
    to: float
    converged: bool
    parameters: pd.DataFrame  # as in CalibrationResult
    forecasts: list[VariableForecast]


@dataclass(slots=True)
class ForecastResult:
    spec: ForecastSpec
    calibration: CalibrationSpec
    times: np.ndarray
    checks: list[ForecastCheck]
    scores: list[tuple[str, str, Score]]  # variable, data; over the points of all checks
    evaluations: int
    warnings: list[str] = field(default_factory=list)


# -- scores --------------------------------------------------------------------------------


def crps(sample: np.ndarray, value: float) -> float:
    """Continuous ranked probability score of a sample of the prediction; lower is better.

    ``E|X - y| - E|X - X'| / 2``, in the unit of the data. For a single number it is the
    absolute error.
    """
    ordered = np.sort(sample)
    count = len(ordered)
    # Sum of all |x_i - x_j|, from the ranks.
    spread = 2 * float((2 * np.arange(1, count + 1) - count - 1) @ ordered) / count**2
    return float(np.abs(ordered - value).mean()) - spread / 2


def _score_points(samples: np.ndarray, values: np.ndarray, naive: float) -> np.ndarray:
    """One row per point: error, CRPS, inside 50%, inside 90%, error of the naive forecast."""
    levels = np.percentile(samples, [5, 25, 50, 75, 95], axis=1)
    return np.column_stack(
        [
            levels[2] - values,
            [crps(row, value) for row, value in zip(samples, values.tolist(), strict=True)],
            (levels[1] <= values) & (values <= levels[3]),
            (levels[0] <= values) & (values <= levels[4]),
            naive - values,
        ]
    )


def _summary(rows: np.ndarray) -> Score:
    error, ranked, half, most, naive = rows.T
    rmse, reference = math.sqrt(float((error**2).mean())), math.sqrt(float((naive**2).mean()))
    skill = 1 - rmse / reference if reference > 0 else (0.0 if rmse == 0 else None)
    return Score(
        len(rows), rmse, float(np.abs(error).mean()), float(error.mean()), float(ranked.mean()),
        float(half.mean()), float(most.mean()), reference, skill,
    )  # fmt: skip


# -- what may be known at a cutoff ---------------------------------------------------------


def _inputs(compiled: CompiledModel, node: Node) -> set[str]:
    """Everything that a quantity depends on, at any moment."""
    found = set(node.reads)
    for tree in (node.equation, node.start, node.delay, node.condition, node.shock):
        if tree is not None:
            found |= set(names(tree))
    if node.kind == "hybrid":
        for plan in compiled.groups:
            if node.id in plan.outputs:
                found |= {*plan.start_reads, *plan.reads}
    return found


def series_used(compiled: CompiledModel, variables: Iterable[str]) -> list[str]:
    """Data series that act on the given variables, directly or through others."""
    pending, seen = list(variables), set[str]()
    while pending:
        name = pending.pop()
        if name in compiled.nodes and name not in seen:
            seen.add(name)
            pending.extend(_inputs(compiled, compiled.nodes[name]))
    return [name for name in compiled.model.data if name in seen]


def _known_until(compiled: CompiledModel, series: Iterable[str], cutoff: float) -> CompiledModel:
    """The model as it could have been written at the cutoff, without later measurements."""
    data = dict(compiled.model.data)
    for name in series:
        item = data[name]
        kept = [(t, v) for t, v in zip(item.numbers, item.values, strict=True) if t <= cutoff]
        data[name] = item.model_copy(
            update={"times": [t for t, _ in kept], "values": [v for _, v in kept]}
        )
    return compile_model(compiled.model.model_copy(update={"data": data, "forecasts": {}}))


def _uses_end(compiled: CompiledModel) -> bool:
    """Whether results depend on the end of the run, which then must not be moved."""
    return "final_time" in json.dumps(compiled.model.model_dump(mode="json"))


def _until(time: TimeSpec, moment: float) -> TimeSpec:
    """The run up to the first saved time at or after ``moment``."""
    saves = math.ceil((moment - time.start) / (time.step * time.save_every) - 1e-9)
    steps = min(max(saves, 1) * time.save_every, time.steps)
    if steps == time.steps:
        return time
    return time.model_copy(update={"stop": time.start + steps * time.step})


def _moments(
    compiled: CompiledModel, spec: ForecastSpec, time: TimeSpec
) -> list[tuple[float, str]]:
    """Cutoffs in order of time, with their names for messages."""
    origin, unit, issues, found = compiled.model.time.origin, time.unit, [], []
    for moment in spec.cutoffs:
        if isinstance(moment, str):
            if origin is None:
                message = "dates need time.origin, the date at time 0"
                issues.append(Issue("forecast.cutoffs", message))
                continue
            value = to_time(parse_date(moment), origin, unit)
        else:
            value = float(moment)
        dates = labels([value], origin, unit) if origin else None
        name = f"{value:g} ({dates[0]})" if dates else f"{value:g}"
        if not time.start < value < time.stop:
            message = f"the cutoff {name} is not inside the run"
            issues.append(Issue("forecast.cutoffs", message))
        found.append((value, name))
    if issues:
        raise ModelError(issues)
    return sorted(dict(found).items())


def _check_data(
    compiled: CompiledModel,
    calibration: CalibrationSpec,
    cutoffs: list[tuple[float, str]],
    time: TimeSpec,
) -> None:
    """Refuse cutoffs with too few measurements before them, and explain how many are needed."""
    issues = []
    for cutoff, name in cutoffs:
        total = 0
        for item in calibration.observations:
            series = compiled.model.data.get(item.data)
            if series is None:
                raise ModelError([Issue("forecast", f"unknown data series '{item.data}'")])
            count = sum(time.start <= t <= cutoff for t in series.numbers)
            total += count
            if count < 2:
                message = (
                    f"the cutoff {name} leaves {count} measurement{'' if count == 1 else 's'} of "
                    f"'{item.data}': at least 2 are needed, so choose a later cutoff"
                )
                issues.append(Issue("forecast.cutoffs", message))
        # As many parameters as points fit exactly, and then nothing is left to judge the error.
        needed = len(calibration.parameters) + 1
        guessed = any(item.sd is None for item in calibration.observations)
        if guessed and total < needed and not issues:
            message = (
                f"the cutoff {name} leaves {total} measurements for {needed - 1} parameters and "
                f"the measurement error: at least {needed} are needed. Choose a later cutoff, or "
                "give the sd of the observations"
            )
            issues.append(Issue("forecast.cutoffs", message))
    if issues:
        raise ModelError(issues)


def _warnings(
    compiled: CompiledModel, calibration: CalibrationSpec, cutoffs: list[tuple[float, str]]
) -> list[str]:
    observed = {item.data for item in calibration.observations}
    found = []
    for name in series_used(compiled, [o.variable for o in calibration.observations]):
        if name in observed:
            found.append(
                f"The model uses the measurements '{name}' as an input as well as comparing "
                "itself with them. After a cutoff this input keeps its last known value, but "
                "before it the model is told what it should explain."
            )
        elif max(compiled.model.data[name].numbers) > cutoffs[0][0]:
            found.append(
                f"The model uses the data '{name}' as an input, including values after the "
                "cutoff. The scores hold only if these could have been known in advance."
            )
    if is_random(compiled):
        found.append(
            "The model has random noise and is calibrated on one path of it, so the ranges of "
            "the parameters are too narrow."
        )
    return found


# -- prediction ----------------------------------------------------------------------------


@dataclass(slots=True)
class _Prediction:
    """What the posterior says about every observed variable."""

    times: np.ndarray
    values: np.ndarray  # time x variable x draw
    spreads: np.ndarray  # observation x draw: size of the measurement error
    errors: np.ndarray  # draw x error: standard normal numbers

    def samples(self, centre: np.ndarray, observation: int, error: str) -> np.ndarray:
        """Rows of ``centre`` (row x draw) with measurement errors: row x (draws * errors)."""
        shift = self.spreads[observation][:, None] * self.errors
        with np.errstate(over="ignore"):
            if error == "lognormal":
                found = centre[:, :, None] * np.exp(shift)
            else:
                found = centre[:, :, None] + shift
        return np.asarray(found.reshape(len(centre), -1))


def _predict(
    known: CompiledModel,
    calibration: CalibrationSpec,
    fitted: CalibrationResult,
    overrides: Mapping[str, float] | None,
    until: TimeSpec,
    time: TimeSpec,
    seed: int | None,
    rng: np.random.Generator,
    progress: Progress,
) -> _Prediction:
    likelihood = _Likelihood(calibration.observations, known, until)
    outputs = likelihood.outputs
    room = MAX_VALUES // ((time.steps // time.save_every + 1) * len(outputs))
    draws = min(_DRAWS, len(fitted.samples), max(_MIN_DRAWS, room))
    check_size(time, draws * len(outputs))
    chosen = {str(n): fitted.samples[n].to_numpy()[:draws] for n in fitted.samples}
    full = constant_samples(known, overrides, chosen)
    times = np.empty(0)

    def keep(found: np.ndarray, values: np.ndarray) -> np.ndarray:
        nonlocal times
        times = found
        return values

    values = evaluate(
        known, full, outputs, keep, time=time, seed=seed, progress=progress, futures=None
    )
    if is_random(known):
        # The error is what the calibration saw, on the path of the noise that it used.
        rows = evaluate(known, full, outputs, likelihood.residuals, time=until, seed=seed)
    else:
        rows = likelihood.residuals(times, values)
    good = np.isfinite(values).all(axis=(0, 1)) & np.isfinite(rows).all(axis=0)
    if good.sum() < draws / 2:
        raise SimulationError(
            f"{draws - int(good.sum())} of {draws} runs fail after the end of the data: use "
            "narrower priors or a smaller step"
        )
    values, rows = values[:, :, good], rows[:, good]
    spreads = np.empty((len(likelihood.parts), values.shape[2]))
    for index, ((item, _, seen, guess), block) in enumerate(
        zip(likelihood.parts, likelihood.blocks, strict=True)
    ):
        if item.sd is not None:
            spreads[index] = item.sd
        else:
            # Its distribution given the parameters, under the prior that the likelihood uses.
            squares = guess**2 + (rows[block] ** 2).sum(axis=0)
            spreads[index] = np.sqrt(squares / rng.chisquare(len(seen) + 1, values.shape[2]))
    # Strata make few errors per draw enough, and the same ones at all times keep bands smooth.
    unit = (np.arange(_ERRORS) + rng.random((values.shape[2], _ERRORS))) / _ERRORS
    return _Prediction(times, values, spreads, special.ndtri(np.clip(unit, 1e-12, 1 - 1e-12)))


def _band(prediction: _Prediction, column: int, observation: int, error: str) -> pd.DataFrame:
    centre = prediction.values[:, column]
    found = np.empty((len(centre), len(PERCENTILES) + 1))
    size = max(1, 5_000_000 // (centre.shape[1] * _ERRORS))
    for start in range(0, len(centre), size):
        part = prediction.samples(centre[start : start + size], observation, error)
        found[start : start + size, :-1] = np.percentile(part, list(PERCENTILES.values()), axis=1).T
        found[start : start + size, -1] = part.mean(axis=1)
    index = pd.Index(prediction.times, name="time")
    return pd.DataFrame(found, columns=[*PERCENTILES, "mean"], index=index)


def run_forecast(
    compiled: CompiledModel,
    spec: ForecastSpec,
    overrides: Mapping[str, float] | None = None,
    *,
    time: TimeSpec | None = None,
    seed: int | None = None,
    progress: Progress | None = None,
) -> ForecastResult:
    """Calibrate with the data up to each cutoff and compare what follows with the predictions.

    The predictive distribution mixes 1000 draws from the posterior with 10 measurement errors
    each. Its median is the prediction that errors refer to. The bands continue to the last time
    that any check predicts; scores use only the points up to the check's own end.
    """
    time = time or compiled.model.time
    calibration = compiled.model.calibration.get(spec.calibration)
    if calibration is None:
        message = f"unknown calibration '{spec.calibration}'"
        raise ModelError([Issue("forecast.calibration", message)])
    cutoffs = _moments(compiled, spec, time)
    _check_data(compiled, calibration, cutoffs, time)
    whole = _uses_end(compiled)
    ends = [min(c + (spec.horizon or math.inf), time.stop) for c, _ in cutoffs]
    span = time if whole else _until(time, max(ends))
    observed = list(dict.fromkeys(item.data for item in calibration.observations))
    checks: list[ForecastCheck] = []
    collected: list[list[np.ndarray]] = [[] for _ in calibration.observations]
    evaluations = 0
    times = np.empty(0)
    for index, ((cutoff, name), end) in enumerate(zip(cutoffs, ends, strict=True)):

        def part(low: float, high: float, index: int = index) -> Progress:
            """The share of the work between two points of this check."""

            def report(fraction: float) -> None:
                if progress is not None:
                    progress((index + low + (high - low) * fraction) / len(cutoffs))

            return report

        known = _known_until(compiled, observed, cutoff)
        until = time if whole else _until(time, cutoff)
        try:
            fitted = run_calibration(
                known, calibration, overrides, time=until, seed=seed,
                progress=part(0, 0.85),
            )  # fmt: skip
            prediction = _predict(
                known, calibration, fitted, overrides, until, span, seed,
                np.random.default_rng([calibration.seed, index]),
                part(0.85, 0.98),
            )  # fmt: skip
        except SimulationError as error:
            raise SimulationError(f"with the data up to {name}: {error}") from error
        times = prediction.times
        evaluations += fitted.evaluations + min(_DRAWS, len(fitted.samples))
        columns = list(dict.fromkeys(item.variable for item in calibration.observations))
        forecasts = []
        for number, item in enumerate(calibration.observations):
            column = columns.index(item.variable)
            series = compiled.model.data[item.data]
            when, value = np.array(series.numbers), np.array(series.values)
            inside = (when >= time.start) & (when <= end)
            when, value = when[inside], value[inside]
            seen = when <= cutoff
            score = None
            if not seen.all():
                centre = at_times(prediction.values[:, column], times, when[~seen])
                samples = prediction.samples(centre, number, item.error)
                rows = _score_points(samples, value[~seen], float(value[seen][-1]))
                collected[number].append(rows)
                score = _summary(rows)
            points = pd.DataFrame({"time": when, "value": value, "seen": seen})
            band = _band(prediction, column, number, item.error)
            forecasts.append(VariableForecast(item.variable, item.data, band, points, score))
            part(0.98, 1)((number + 1) / len(calibration.observations))
        checks.append(ForecastCheck(cutoff, end, fitted.converged, fitted.parameters, forecasts))
    scores = [
        (item.variable, item.data, _summary(np.concatenate(rows)))
        for item, rows in zip(calibration.observations, collected, strict=True)
        if rows
    ]
    warnings = _warnings(compiled, calibration, cutoffs)
    return ForecastResult(spec, calibration, times, checks, scores, evaluations, warnings)
