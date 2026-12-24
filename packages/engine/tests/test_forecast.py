"""Forecast checks against closed forms: linear models with normal priors and errors."""

import math

import numpy as np
import pytest
from scipy import stats

from stockflow.compiler import compile_model
from stockflow.errors import Cancelled, ModelError, SimulationError
from stockflow.forecast import crps, run_forecast, series_used
from stockflow.loader import build_model
from stockflow.schema import ForecastSpec

TIMES = np.arange(0, 21.0)
PRIOR = {
    "slope": {"distribution": "normal", "mean": 1, "sd": 0.5},
    "start": {"distribution": "normal", "mean": 5, "sd": 2},
}


def line(values, *, times=TIMES, sd=1.0, samples=2000, prior=PRIOR, error="normal", **sections):
    observation = {"variable": "x", "data": "seen", "error": error}
    if sd is not None:
        observation["sd"] = sd
    return compile_model(
        build_model(
            {
                "name": "line",
                "time": {"stop": 20, "step": 1},
                "constants": {"slope": 1, "start": 5},
                "stocks": {"x": {"initial": "start", "net_flow": "slope"}},
                "data": {"seen": {"times": list(times), "values": list(values)}},
                "calibration": {
                    "c": {"observations": [observation], "parameters": prior, "samples": samples}
                },
                **sections,
            }
        )
    )


def check(model, cutoffs=(10,), **options):
    fields = {k: options.pop(k) for k in ("horizon",) if k in options}
    spec = ForecastSpec.model_validate({"calibration": "c", "cutoffs": list(cutoffs), **fields})
    return run_forecast(model, spec, **options)


@pytest.fixture(scope="module")
def noisy():
    return 5.5 + 1.2 * TIMES + np.random.default_rng(4).normal(0, 1, 21)


def test_crps_of_a_normal_sample_matches_the_closed_form():
    law = stats.norm(3, 2)
    sample = law.ppf((np.arange(20_000) + 0.5) / 20_000)
    for value in (3.0, 4.7, -6.0):
        z = (value - 3) / 2
        exact = 2 * (
            z * (2 * stats.norm.cdf(z) - 1) + 2 * stats.norm.pdf(z) - 1 / math.sqrt(math.pi)
        )
        assert crps(sample, value) == pytest.approx(exact, rel=1e-3)
    assert crps(np.array([2.0]), 5) == 3  # a single number: the absolute error
    assert crps(np.array([0.0, 1.0]), 0) == pytest.approx(0.25)


def test_bands_and_scores_match_the_posterior_predictive(noisy):
    known = TIMES <= 10
    design = np.column_stack([TIMES, np.ones(21)])
    precision = design[known].T @ design[known] + np.diag([1 / 0.25, 1 / 4])
    covariance = np.linalg.inv(precision)
    mean = covariance @ (design[known].T @ noisy[known] + np.array([1 / 0.25, 5 / 4]))
    centre = design @ mean
    spread = np.sqrt(np.einsum("ij,jk,ik->i", design, covariance, design) + 1)

    result = check(line(noisy, samples=8000))
    (found,) = result.checks
    assert found.converged
    (forecast,) = found.forecasts
    bands = forecast.bands
    assert list(bands.index) == list(TIMES)
    for level, column in ((0.05, "p05"), (0.25, "p25"), (0.5, "p50"), (0.95, "p95")):
        exact = centre + spread * stats.norm.ppf(level)
        assert np.abs((bands[column] - exact) / spread).max() < 0.12, column
    assert np.abs((bands["mean"] - centre) / spread).max() < 0.1

    later, error = ~known, (centre - noisy)[~known]
    score = forecast.score
    assert score.points == 10
    assert forecast.points["seen"].tolist() == known.tolist()
    assert score.rmse == pytest.approx(math.sqrt((error**2).mean()), abs=0.1)
    assert score.mae == pytest.approx(np.abs(error).mean(), abs=0.1)
    assert score.bias == pytest.approx(error.mean(), abs=0.1)
    z, sd = -error / spread[later], spread[later]
    exact = sd * (z * (2 * stats.norm.cdf(z) - 1) + 2 * stats.norm.pdf(z) - 1 / math.sqrt(math.pi))
    assert score.crps == pytest.approx(exact.mean(), abs=0.05)
    naive = math.sqrt(((noisy[10] - noisy[11:]) ** 2).mean())
    assert score.naive_rmse == pytest.approx(naive)
    assert score.skill == pytest.approx(1 - score.rmse / naive)


def test_coverage_is_nominal_when_the_model_is_true():
    # Parameters come from the prior and errors from the model, so that by construction 50% and
    # 90% of the points lie in the bands. Points of one data set share its parameters: the data
    # set is the independent unit, which gives a standard error of at most 0.5 / sqrt(80).
    rng, half, most = np.random.default_rng(11), [], []
    for _ in range(80):
        slope, start = rng.normal(1, 0.5), rng.normal(5, 2)
        data = start + slope * TIMES + rng.normal(0, 1, 21)
        score = check(line(data, samples=400), cutoffs=[6]).checks[0].forecasts[0].score
        half.append(score.coverage_50)
        most.append(score.coverage_90)
    for shares, wanted in ((half, 0.5), (most, 0.9)):
        error = np.std(shares) / math.sqrt(len(shares))
        assert abs(np.mean(shares) - wanted) < 3.5 * error, (np.mean(shares), error)
        assert error < 0.05


@pytest.mark.parametrize("sd", [1.0, None])
def test_later_data_cannot_reach_the_calibration(noisy, sd):
    # Wild values after the cutoff, also between two saved times, change the scores only.
    times = np.append(TIMES[:11], [10.5, *TIMES[11:]])
    values = np.append(noisy[:11], [9.0, *noisy[11:]])
    wild = np.where(times > 10, 1e6, values)
    quiet, loud = (check(line(v, times=times, sd=sd)).checks[0] for v in (values, wild))
    assert quiet.parameters.equals(loud.parameters)
    assert quiet.forecasts[0].bands.equals(loud.forecasts[0].bands)
    assert loud.forecasts[0].score.rmse > 1e5 > quiet.forecasts[0].score.rmse
    # Nor does it matter whether later data exist at all.
    alone = check(line(values[:11], times=times[:11], sd=sd)).checks[0]
    assert alone.parameters.equals(quiet.parameters)
    assert alone.forecasts[0].score is None


def test_data_that_drive_the_model_do_not_leak_and_are_reported(noisy):
    def model(values):
        return line(
            values,
            auxiliaries={"pull": "0.1 * (seen - x)"},
            stocks={"x": {"initial": "start", "net_flow": "slope + pull"}},
        )

    assert series_used(model(noisy), ["x"]) == ["seen"]
    quiet = check(model(noisy))
    loud = check(model(np.where(TIMES > 10, 1e6, noisy)))
    assert quiet.checks[0].forecasts[0].bands.equals(loud.checks[0].forecasts[0].bands)
    assert "'seen' as an input" in quiet.warnings[0]
    # Comparing with the data elsewhere in the model is harmless.
    assert not check(line(noisy, auxiliaries={"gap": "seen - x"})).warnings


def test_known_future_of_an_input_is_reported(noisy):
    data = {
        "seen": {"times": list(TIMES), "values": list(noisy)},
        "rain": {"times": [0, 20], "values": [0, 0.1]},
    }
    stocks = {"x": {"initial": "start", "net_flow": "slope + rain"}}
    result = check(line(noisy, data=data, stocks=stocks))
    assert "'rain'" in result.warnings[0]
    assert "after the cutoff" in result.warnings[0]


def test_the_unknown_error_is_part_of_the_bands():
    # The error is estimated from many points, so the bands approach those of the true error.
    times = np.arange(0, 20.01, 0.25)
    data = 5 + times + np.random.default_rng(5).normal(0, 3, len(times))
    prior = {"slope": {"min": 0.9, "max": 1.1}, "start": {"min": 4.5, "max": 5.5}}
    bands = check(line(data, times=times, sd=None, prior=prior), [15]).checks[0].forecasts[0].bands
    width = (bands["p95"] - bands["p05"]).loc[17.0]
    assert width == pytest.approx(2 * 1.645 * 3, rel=0.2)


def test_lognormal_errors_multiply():
    rng = np.random.default_rng(6)
    data = (5 + TIMES) * np.exp(rng.normal(0, 0.2, 21))
    prior = {"slope": {"min": 0.99, "max": 1.01}, "start": {"min": 4.95, "max": 5.05}}
    model = line(data, sd=0.2, prior=prior, error="lognormal")
    row = check(model).checks[0].forecasts[0].bands.loc[15.0]
    assert row["p95"] / row["p50"] == pytest.approx(math.exp(1.645 * 0.2), rel=0.02)
    assert row["p50"] / row["p05"] == pytest.approx(math.exp(1.645 * 0.2), rel=0.02)
    assert row["mean"] == pytest.approx(20 * math.exp(0.02), rel=0.01)


def test_cutoffs_horizon_and_scores_over_all_checks(noisy):
    result = check(line(noisy, samples=600), [15, 5], horizon=4)
    assert [(c.cutoff, c.to) for c in result.checks] == [(5, 9), (15, 19)]
    assert result.times[-1] == 19
    points = [c.forecasts[0].score for c in result.checks]
    assert [p.points for p in points] == [4, 4]
    ((variable, data, score),) = result.scores
    assert (variable, data, score.points) == ("x", "seen", 8)
    assert score.rmse == pytest.approx(math.sqrt((points[0].rmse ** 2 + points[1].rmse ** 2) / 2))
    assert result.checks[0].forecasts[0].points["time"].max() == 9


def test_dates_are_cutoffs(noisy):
    time = {"stop": 20, "step": 1, "unit": "day", "origin": "2024-01-01"}
    model = line(noisy, samples=400, time=time)
    assert check(model, ["2024-01-11"]).checks[0].cutoff == 10
    with pytest.raises(ModelError, match=r"40 \(2024-02-10\) is not inside"):
        check(model, ["2024-02-10"])
    with pytest.raises(ModelError, match=r"need time\.origin"):
        check(line(noisy), ["2024-01-11"])


def test_mistakes_name_the_cutoff(noisy):
    with pytest.raises(ModelError, match=r"cutoff 0\.5 leaves 1 measurement of 'seen'"):
        check(line(noisy), [0.5, 10])
    with pytest.raises(ModelError, match=r"cutoff 1 leaves 2 measurements for 2 parameters"):
        check(line(noisy, sd=None), [1])
    with pytest.raises(ModelError, match="unknown calibration"):
        run_forecast(line(noisy), ForecastSpec(calibration="no", cutoffs=[5]))
    failing = {"x": {"initial": "start", "net_flow": "ln(slope - 100)"}}
    with pytest.raises(SimulationError, match="data up to 10: cannot compute 'x' at time 0"):
        check(line(noisy, stocks=failing))


def test_a_model_that_knows_its_end_keeps_it(noisy):
    stocks = {"x": {"initial": "start", "net_flow": "slope * final_time / 20"}}
    plain, ends = check(line(noisy)), check(line(noisy, stocks=stocks))
    first, second = (r.checks[0].forecasts[0].bands["p50"].to_numpy() for r in (plain, ends))
    assert first == pytest.approx(second, abs=0.15)


def test_noise_of_the_model_widens_the_bands():
    stocks = {"x": {"initial": "start", "net_flow": "slope", "noise": "2"}}
    prior = {"slope": {"min": 0.99, "max": 1.01}}
    result = check(line(5 + TIMES, prior=prior, stocks=stocks, samples=400), [4])
    # Brownian motion: the variance is 4 t, and the measurement adds 1.
    bands = result.checks[0].forecasts[0].bands
    width = bands["p95"] - bands["p05"]
    assert width.loc[16.0] == pytest.approx(2 * 1.645 * math.sqrt(4 * 16 + 1), rel=0.1)
    assert "random noise" in result.warnings[0]


def test_progress_grows_and_cancels(noisy):
    seen = []
    check(line(noisy, samples=400), [5, 10], progress=seen.append)
    assert seen == sorted(seen)
    assert seen[-1] == pytest.approx(1)

    def stop(fraction):
        if fraction > 0.3:
            raise Cancelled

    with pytest.raises(Cancelled):
        check(line(noisy, samples=400), [5, 10], progress=stop)


def test_processes_can_be_forecast():
    text = {
        "name": "clinic",
        "time": {"stop": 8, "step": 1},
        "constants": {"rate": 5},
        "processes": {"desk": {"arrivals": "rate", "stages": [{"name": "talk", "duration": 0.1}]}},
        "data": {
            "seen": {"times": list(range(1, 9)), "values": [9, 21, 29, 41, 50, 62, 69, 80]},
        },
        "calibration": {
            "c": {
                "observations": [{"variable": "desk_arrived", "data": "seen", "sd": 3}],
                "parameters": {"rate": {"min": 2, "max": 20}},
                "samples": 200,
            }
        },
    }  # fmt: skip
    result = check(compile_model(build_model(text)), [4])
    band = result.checks[0].forecasts[0].bands.loc[8.0]
    assert band["p05"] < 80 < band["p95"]
