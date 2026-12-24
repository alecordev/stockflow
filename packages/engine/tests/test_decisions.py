import json
import math

import numpy as np
import pytest
from scipy import stats

from stockflow.decisions import (
    crowding,
    effective_size,
    run_calibration,
    run_policy,
    run_tests,
    sort_fronts,
    split_rhat,
)
from stockflow.errors import Cancelled, ModelError, SimulationError
from stockflow.schema import CalibrationSpec, PolicySpec
from stockflow.simulate import run

TIMES = np.arange(0, 11.0)
SEEN = 3 + 0.7 * TIMES + np.random.default_rng(3).normal(0, 0.5, 11)
LINE = {
    "time": {"stop": 10, "step": 1},
    "constants": {"slope": 1, "start": 0},
    "stocks": {"x": {"initial": "start", "inflows": ["f"]}},
    "flows": {"f": "slope"},
    "data": {"seen": {"times": TIMES.tolist(), "values": SEEN.tolist()}},
}
SQUARES = {
    "time": {"stop": 1, "step": 1},
    "constants": {"x": 5, "e": 0},
    "auxiliaries": {"near_zero": "(x + e) ** 2", "near_two": "(x + e - 2) ** 2"},
}
GOALS = {
    "objectives": [
        {"variable": "near_zero", "goal": "minimize"},
        {"variable": "near_two", "goal": "minimize"},
    ],
    "parameters": {"x": [-10, 10]},
}


def calibrate(model, **spec):
    observations = spec.pop("observations", [{"variable": "x", "data": "seen", "sd": 0.5}])
    return run_calibration(
        model, CalibrationSpec.model_validate({"observations": observations, **spec})
    )


def policy(model, **changes):
    return run_policy(model, PolicySpec.model_validate({**GOALS, **changes}))


# -- calibration ---------------------------------------------------------------------------


def test_posterior_of_a_line_matches_the_closed_form(make):
    # Normal priors, known normal errors: the posterior is normal with these moments.
    design = np.column_stack([TIMES, np.ones(11)])
    covariance = np.linalg.inv(design.T @ design / 0.5**2 + np.diag([1, 1 / 4]))
    mean = covariance @ (design.T @ SEEN / 0.5**2)
    result = calibrate(
        make(**LINE),
        samples=20_000,
        parameters={
            "slope": {"distribution": "normal", "mean": 0, "sd": 1},
            "start": {"distribution": "normal", "mean": 0, "sd": 2},
        },
    )
    sd = np.sqrt(np.diag(covariance))
    table = result.parameters
    assert ((table["mean"] - mean) / sd).to_numpy() == pytest.approx([0, 0], abs=0.06)
    assert table["sd"].to_numpy() == pytest.approx(sd, rel=0.05)
    assert table["p05"].to_numpy() == pytest.approx(mean - 1.645 * sd, abs=0.08 * sd.max())
    assert table["best"].to_numpy() == pytest.approx(mean, abs=1e-4)
    assert result.samples.corr().iloc[0, 1] == pytest.approx(covariance[0, 1] / sd.prod(), abs=0.03)
    assert result.converged
    assert table["before"].tolist() == [1, 0]
    # The band of x(t) = start + slope * t follows from the same distribution.
    band = result.bands["x"].loc[5.0]
    spread = math.sqrt(np.array([5, 1]) @ covariance @ np.array([5, 1]))
    assert band["mean"] == pytest.approx(mean @ [5, 1], abs=0.2 * spread)
    assert band["p95"] - band["p05"] == pytest.approx(2 * 1.645 * spread, rel=0.15)
    assert [r.name for r in result.runs] == ["base", "best"]


def test_an_unknown_error_gives_a_student_posterior(make):
    # With the documented prior of the error (one degree of freedom, 5% of the spread), the
    # integral over it is analytic. Compare with the integral over a fine grid of the slope.
    model = make(**LINE)
    result = calibrate(
        model,
        observations=[{"variable": "x", "data": "seen"}],
        parameters={"slope": {"min": -3, "max": 3}},
        samples=10_000,
    )
    grid = np.linspace(-3, 3, 60_001)
    squares = ((grid[:, None] * TIMES - SEEN) ** 2).sum(axis=1)
    guess = 0.05 * SEEN.std()
    density = (guess**2 + squares) ** (-(11 + 1) / 2)
    density /= density.sum()
    mean = float(grid @ density)
    sd = math.sqrt(float((grid - mean) ** 2 @ density))
    row = result.parameters.loc["slope"]
    assert row["mean"] == pytest.approx(mean, abs=0.06 * sd)
    assert row["sd"] == pytest.approx(sd, rel=0.07)


@pytest.mark.parametrize("error", ["normal", "lognormal"])
def test_exact_data_give_back_the_true_parameters(make, error):
    true = {"r": 0.413, "K": 87.3, "x0": 4.21}
    sections = {
        "time": {"stop": 30, "step": 0.25, "method": "rk4"},
        "constants": {"r": 0.2, "K": 100, "x0": 10},
        "stocks": {"x": {"initial": "x0", "net_flow": "r * x * (1 - x / K)"}},
    }
    series = run(make(**sections), true).frame["x"].iloc[::8]
    data = {"seen": {"times": series.index.tolist(), "values": series.tolist()}}
    result = calibrate(
        make(**sections, data=data),
        observations=[{"variable": "x", "data": "seen", "error": error}],
        parameters={
            "r": {"min": 0, "max": 2},
            "K": {"min": 10, "max": 500},
            "x0": {"min": 0.1, "max": 50},
        },
    )
    assert result.converged
    for name, value in true.items():
        assert result.parameters.loc[name, "best"] == pytest.approx(value, rel=1e-4)
        assert result.parameters.loc[name, "p05"] < value < result.parameters.loc[name, "p95"]


def test_parameters_without_influence_keep_their_prior(make):
    model = make(**{**LINE, "constants": {**LINE["constants"], "idle": 2}})
    prior = {"distribution": "triangular", "min": 0, "mode": 1, "max": 5}
    result = calibrate(model, parameters={"slope": {"min": 0, "max": 2}, "idle": prior})
    law = stats.triang(0.2, 0, 5)
    row = result.parameters.loc["idle"]
    assert row["mean"] == pytest.approx(law.mean(), abs=0.12)
    assert row["p95"] == pytest.approx(law.ppf(0.95), abs=0.2)


def test_two_equal_explanations_share_the_posterior(make):
    model = make(
        time={"stop": 5, "step": 1},
        constants={"a": 1},
        stocks={"x": {"net_flow": "a ** 2"}},
        data={"seen": {"times": [1, 3, 5], "values": [4, 12, 20]}},
    )
    result = calibrate(model, parameters={"a": {"min": -5, "max": 5}})
    assert (result.samples["a"] > 0).mean() == pytest.approx(0.5, abs=0.08)
    assert result.samples["a"].abs().mean() == pytest.approx(2, abs=0.05)
    assert result.converged


def test_diagnostics_on_known_chains():
    rng = np.random.default_rng(1)
    free = rng.standard_normal((200, 4, 10))
    assert split_rhat(free) < 1.01
    assert effective_size(free) == pytest.approx(8000, rel=0.3)
    # An autoregressive chain keeps (1 - a) / (1 + a) of its draws: a third for a = 0.5.
    slow = np.empty((2000, 4, 5))
    slow[0] = rng.standard_normal((4, 5))
    for step in range(1, 2000):
        slow[step] = 0.5 * slow[step - 1] + math.sqrt(0.75) * rng.standard_normal((4, 5))
    assert effective_size(slow) == pytest.approx(slow.size / 3, rel=0.25)
    apart = free + np.array([0, 0, 0, 3])[None, :, None]
    assert split_rhat(apart) > 1.05
    wide = free * np.array([1, 1, 1, 5])[None, :, None]
    assert split_rhat(wide) > 1.05
    assert split_rhat(np.ones((20, 4, 4))) > 1.05


def test_calibration_explains_wrong_specs(make):
    model, prior = make(**LINE), {"slope": {"min": 0, "max": 1}}
    with pytest.raises(ModelError, match="not a constant"):
        calibrate(model, parameters={"f": {"min": 0, "max": 1}})
    with pytest.raises(ModelError, match="unknown data series"):
        calibrate(model, observations=[{"variable": "x", "data": "no"}], parameters=prior)
    low = make(**{**LINE, "data": {"seen": {"times": [1, 2], "values": [0, 1]}}})
    with pytest.raises(ModelError, match="above zero"):
        calibrate(
            low,
            observations=[{"variable": "x", "data": "seen", "error": "lognormal"}],
            parameters=prior,
        )
    late = make(**{**LINE, "data": {"seen": {"times": [50], "values": [1]}}})
    with pytest.raises(ModelError, match="no data points"):
        calibrate(late, parameters=prior)
    broken = make(**{**LINE, "flows": {"f": "sqrt(slope - 9)"}, "constants": {"slope": 9}
                     | {"start": 0}})  # fmt: skip
    with pytest.raises(SimulationError, match="priors"):
        calibrate(broken, parameters=prior)


# -- policies ------------------------------------------------------------------------------


def test_front_of_two_parabolas(make):
    # Between 0 and 2 every x is a compromise; nothing outside is.
    result = policy(make(**SQUARES))
    x = result.parameters["x"].to_numpy()
    assert x.min() == pytest.approx(0, abs=0.03)
    assert x.max() == pytest.approx(2, abs=0.03)
    assert np.diff(np.sort(x)).max() < 0.15
    assert np.sqrt(result.objectives).sum(axis=1) == pytest.approx(2, abs=0.05)
    assert x[result.balanced] == pytest.approx(1, abs=0.1)
    assert result.baseline == [25, 9]
    assert result.feasible
    assert result.evaluations == 40 * 41 + 1
    assert [r.name for r in result.runs] == ["base", "balanced"]


def test_front_with_five_parameters(make):
    # ZDT1: the front is f2 = 1 - sqrt(f1), reached only with p1 = ... = p4 = 0.
    model = make(
        time={"stop": 1, "step": 1},
        constants={f"p{i}": 0.5 for i in range(5)},
        auxiliaries={
            "f1": "p0",
            "g": "1 + 9 * (p1 + p2 + p3 + p4) / 4",
            "f2": "g * (1 - sqrt(p0 / g))",
        },
    )
    result = policy(
        model,
        objectives=[{"variable": n, "goal": "minimize"} for n in ("f1", "f2")],
        parameters={f"p{i}": [0, 1] for i in range(5)},
        generations=120,
    )
    f1, f2 = result.objectives.T
    assert np.abs(f2 - (1 - np.sqrt(f1))).max() < 0.03
    assert f1.min() < 0.01
    assert f1.max() > 0.98


def test_constraints_cut_the_front(make):
    model = make(**SQUARES)
    x = policy(model, constraints=[{"variable": "near_zero", "min": 1}]).parameters["x"]
    assert x.min() == pytest.approx(1, abs=0.01)
    assert x.max() == pytest.approx(2, abs=0.03)
    never = policy(model, constraints=[{"variable": "near_zero", "max": -1}])
    assert not never.feasible
    assert never.parameters["x"].abs().max() < 0.05  # as close as possible to the limit


def test_measures_judge_the_same_futures(make):
    # With e uniform on [-1, 1]: E(x + e)^2 = x^2 + 1/3, and the worst case is (|x| + 1)^2.
    model, uncertain = make(**SQUARES), {"e": {"min": -1, "max": 1}}
    mean = policy(model, uncertain=uncertain, futures=200)
    x = mean.parameters["x"].to_numpy()
    assert mean.objectives[:, 0] == pytest.approx(x**2 + 1 / 3, abs=0.01)
    assert mean.futures == 200
    worst = policy(model, uncertain=uncertain, futures=200, measure="worst")
    x = worst.parameters["x"].to_numpy()
    assert worst.objectives[:, 0] == pytest.approx((np.abs(x) + 1) ** 2, rel=0.03)
    # Nine in ten futures give more than x - 0.8.
    level = make(**{**SQUARES, "auxiliaries": {"y": "x + e"}})
    goal = [{"variable": "y", "goal": "maximize"}]
    best = policy(level, objectives=goal, uncertain=uncertain, futures=500, measure="p10")
    assert best.objectives[best.balanced, 0] == pytest.approx(10 - 0.8, abs=0.02)
    assert best.parameters["x"].iloc[best.balanced] == pytest.approx(10, abs=1e-3)


def test_policies_of_a_random_model_meet_the_same_luck(make):
    model = make(
        time={"stop": 4, "step": 1},
        constants={"x": 0},
        auxiliaries={"y": "random_normal(-9, 9, 0, 1) - (x - 1) ** 2"},
    )
    goal = [{"variable": "y", "goal": "maximize", "reduce": "mean"}]
    result = policy(
        model, objectives=goal, parameters={"x": [-3, 3]}, futures=10, generations=25
    )  # fmt: skip
    # The luck is a constant shift, so the optimum is exact in spite of the noise.
    assert result.futures == 10
    assert result.parameters["x"].iloc[0] == pytest.approx(1, abs=0.02)


def test_policies_that_fail_are_avoided(make):
    model = make(**{**SQUARES, "auxiliaries": {"y": "sqrt(x)"}, "constants": {"x": 1}})
    goal = [{"variable": "y", "goal": "minimize"}]
    result = policy(model, objectives=goal)
    assert result.parameters["x"].iloc[0] == pytest.approx(0, abs=0.01)
    assert result.parameters["x"].min() >= 0


def test_absurd_policies_are_refused(make):
    model = make(**SQUARES)
    with pytest.raises(ModelError, match="too much work"):
        policy(model, uncertain={"e": {"min": 0, "max": 1}}, futures=1000, population=400,
               generations=500)  # fmt: skip
    with pytest.raises(ModelError, match="not a constant"):
        policy(model, parameters={"near_two": [0, 1]})
    with pytest.raises(ModelError, match="unknown output"):
        policy(model, objectives=[{"variable": "nope", "goal": "minimize"}])


def test_progress_grows_and_can_cancel(make):
    seen: list[float] = []
    model = make(**LINE)
    spec = CalibrationSpec.model_validate(
        {
            "observations": [{"variable": "x", "data": "seen"}],
            "parameters": {"slope": {"min": 0, "max": 2}},
            "samples": 400,
        }
    )
    run_calibration(model, spec, progress=seen.append)
    assert seen == sorted(seen)
    assert seen[-1] == 1

    def stop(fraction: float) -> None:
        if fraction > 0.3:
            raise Cancelled

    with pytest.raises(Cancelled):
        run_calibration(model, spec, progress=stop)
    with pytest.raises(Cancelled):
        run_policy(make(**SQUARES), PolicySpec.model_validate(GOALS), progress=stop)


def test_sorting_and_crowding_by_hand():
    costs = np.array([[1, 4], [2, 2], [4, 1], [3, 3], [4, 4], [0, 0]], dtype=float)
    violation = np.array([0, 0, 0, 0, 0, 1.0])
    rank = sort_fronts(costs, violation)
    assert rank.tolist() == [0, 0, 0, 1, 2, 3]  # breaking a constraint is worse than anything
    space = crowding(costs, rank)
    assert space[1] == pytest.approx(3 / 3 + 3 / 3)
    assert np.isinf(space[[0, 2]]).all()


# -- tests of a model ----------------------------------------------------------------------


def outcomes(model, **options):
    return {t.name: t for t in run_tests(model, **options).tests}


FILLING = {
    "time": {"stop": 10, "step": 1, "unit": "day"},
    "constants": {"rate": {"value": 2, "range": [0, 5]}, "limit": 15},
    "stocks": {"level": {"initial": 0, "inflows": ["filling"]}},
    "flows": {"filling": "rate"},
    "scenarios": {"slow": {"set": {"rate": 1}}},
}


def test_checks_hold_at_every_time_of_their_window(make):
    tests = {
        "positive": "level >= 0",
        "below_limit": "level < limit",
        "early": {"check": "level <= 10", "to": 5},
        "late": {"check": "level >= 12", "from": 6},
        "slow": {"check": "level <= 10", "scenario": "slow"},
        "still": {"check": "level == 0", "set": {"rate": 0}},
        "clock": {"check": "level == rate * (time - initial_time)", "title": "Follows the clock"},
        "outside": {"check": "level >= 0", "from": 3.2, "to": 3.8},
    }
    found = outcomes(make(**FILLING, tests=tests))
    passed = {n for n in tests if found[n].passed}
    assert passed == {"positive", "early", "late", "slow", "still", "clock"}
    assert found["below_limit"].time == 8  # 2 * 8 = 16 is the first value above 15
    assert "level = 16" in found["below_limit"].message
    assert found["clock"].title == "Follows the clock"
    assert not found["clock"].automatic
    assert "no saved time" in found["outside"].message


def test_overrides_and_rounding(make):
    model = make(
        time={"stop": 100, "step": 1},
        constants={"a": 0.1},
        stocks={"x": {"inflows": ["f"]}},
        flows={"f": "a"},
        tests={"sum": "x == a * time", "small": "x <= 10"},
    )
    found = outcomes(model)
    assert found["sum"].passed  # 0.1 added a hundred times is not exactly 10
    assert found["small"].passed
    assert not outcomes(model, overrides={"a": 0.2})["small"].passed


def test_checks_of_arrays_and_lookups(make):
    model = make(
        dimensions={"region": ["north", "south"]},
        constants={"growth": {"dims": ["region"], "value": [1, -1]}},
        stocks={"pop": {"dims": ["region"], "initial": 5, "inflows": ["f"]}},
        flows={"f": {"dims": ["region"], "equation": "growth[region]"}},
        lookups={"double": {"points": [[0, 0], [100, 200]]}},
        time={"stop": 10, "step": 1},
        tests={
            "total": "sum(pop[:]) == 10",
            "south": "pop[south] >= 0",
            "table": "double(pop[north]) == 2 * pop[north]",
        },
    )
    found = outcomes(model)
    assert found["total"].passed
    assert found["table"].passed
    assert found["south"].time == 6


def test_failures_in_extreme_conditions_name_the_cause(make):
    model = make(
        time={"stop": 10, "step": 1},
        constants={"drain": {"value": 1, "range": [0, 3]}, "supply": 2, "delay": 4},
        stocks={"x": {"initial": 10, "net_flow": "supply - drain * 2"}},
        auxiliaries={"y": "sqrt(x)", "z": "supply / delay"},
    )
    found = outcomes(model)
    # drain = 3 removes 4 per step: x is -2 at time 3 and has no square root.
    assert found["auto_ranges"].time == 3
    assert "drain = 3" in found["auto_ranges"].message
    assert "'y'" in found["auto_ranges"].message
    # Without supply x falls by 2 per step, is 0 at time 5 and negative at time 6.
    assert found["auto_zeros"].time == 6
    assert "supply = 0" in found["auto_zeros"].message
    assert "delay" not in found["auto_zeros"].message  # nobody asks to divide by zero


def test_countable_stocks_must_not_be_negative(make):
    def result(**stock):
        model = make(
            time={"stop": 10, "step": 1},
            constants={"out": 2},
            stocks={"x": {"initial": 10, "outflows": ["f"], **stock}},
            flows={"f": "out"},
        )
        return outcomes(model).get("auto_non_negative")

    assert result(unit="people").time == 6
    assert "'x' is -2" in result(unit="people").message
    assert result(unit="people", non_negative=True).passed
    assert result(unit="$") is None  # debts are possible


def test_step_and_unit_checks(make):
    def result(step, method, unit="m/day"):
        return outcomes(
            make(
                time={"stop": 10, "step": step, "method": method, "unit": "day", "save_step": 1},
                constants={"k": {"value": 0.5, "unit": "1/day"}},
                stocks={"x": {"initial": 100, "outflows": ["f"], "unit": "m"}},
                flows={"f": {"equation": "k * x", "unit": unit}},
            )
        )

    coarse = result(1, "euler")["auto_step"]
    assert not coarse.passed
    # Euler at time 1: 50 with step 1, 56.25 with half of it. The largest gap is at time 2:
    # 25 against 0.75 ** 4 * 100 = 31.64.
    assert coarse.time == 1
    assert "6.6%" in coarse.message
    assert result(1, "rk4")["auto_step"].passed
    assert result(1, "rk4")["auto_units"].passed
    assert not result(1, "rk4", unit="kg")["auto_units"].passed


def test_a_model_that_cannot_run_reports_it(make):
    model = make(
        constants={"a": 0}, stocks={"x": {"net_flow": "1 / a"}}, tests={"t": "x >= 0"}
    )  # fmt: skip
    report = run_tests(model)
    assert report.passed == 0
    assert [t.name for t in report.tests] == ["t", "auto_runs"]
    assert "division by zero" in report.tests[1].message


def test_random_models_skip_the_step_check(make):
    model = make(
        time={"stop": 10, "step": 1},
        constants={"a": 1},
        stocks={"x": {"inflows": ["f"]}},
        flows={"f": "random_uniform(0, a)"},
    )
    found = outcomes(model)
    assert "auto_step" not in found
    assert found["auto_runs"].passed


@pytest.mark.parametrize("name", ["epidemic.yaml", "regional-migration.yaml", "supply-chain.yaml"])
def test_examples_pass_their_automatic_tests(examples, name):
    from stockflow.compiler import compile_model
    from stockflow.loader import load

    report = run_tests(compile_model(load(examples / name)))
    assert [t.message for t in report.tests if not t.passed] == []
    assert json.dumps([t.name for t in report.tests])
