"""Value of information against closed forms: linear benefits of normal quantities."""

import math

import numpy as np
import pytest
from scipy import stats

from stockflow.errors import Cancelled, ModelError, SimulationError
from stockflow.information import run_information, value_of_everything, value_of_one
from stockflow.schema import InformationSpec

# Doing nothing gives 0; acting gives mu + x + 0.5 y.
CHOICE = {
    "time": {"stop": 1, "step": 1},
    "constants": {"act": 0, "x": 0, "y": 0, "idle": 0, "mu": 0.4},
    "auxiliaries": {
        "gain": "act * (mu + x + 0.5 * y)",
        "loss": "-gain",
        "fragile": "act * ln(x)",
    },
    "scenarios": {"do": {"set": {"act": 1}}, "double": {"set": {"act": 2}}},
}
STANDARD = {"distribution": "normal", "mean": 0, "sd": 1}


def unit_loss(mean, sd):
    """E[max(0, N(mean, sd))] - max(0, mean)."""
    z = mean / sd
    return sd * stats.norm.pdf(z) + mean * stats.norm.cdf(z) - max(mean, 0)


def value(model, *, progress=None, overrides=None, variable="gain", goal="maximize", **changes):
    spec = {
        "options": ["base", "do"],
        "objective": {"variable": variable, "goal": goal},
        "uncertain": {"x": STANDARD, "y": STANDARD, "idle": STANDARD},
        **changes,
    }
    return run_information(
        model, InformationSpec.model_validate(spec), overrides, progress=progress
    )


def test_values_match_the_closed_form(make):
    result = value(make(**CHOICE), runs=5000)
    assert result.chosen == "do"
    assert result.perfect == pytest.approx(unit_loss(0.4, math.sqrt(1.25)), rel=0.03)
    for name, spread in (("x", 1.0), ("y", 0.5)):
        exact, found = unit_loss(0.4, spread), result.values[name]
        assert found.value == pytest.approx(exact, abs=0.012), name
        assert found.low <= exact <= found.high, name
        assert 0 <= found.low <= found.value <= found.high <= result.perfect
    assert result.values["idle"].value < 0.002
    # Expected benefit given x: 0.4 + x for acting, and 0 otherwise.
    curve = result.curves["x"]
    assert curve["base"].to_numpy() == pytest.approx(np.zeros(len(curve)), abs=1e-12)
    assert curve["do"].to_numpy() == pytest.approx(0.4 + curve.index.to_numpy(), abs=0.05)


def test_minimising_a_loss_is_maximising_the_gain(make):
    model = make(**CHOICE)
    gain, loss = value(model), value(model, variable="loss", goal="minimize")
    assert loss.chosen == gain.chosen
    assert loss.perfect == pytest.approx(gain.perfect)
    assert loss.perfect > 0
    for name in gain.values:
        assert loss.values[name].value == pytest.approx(gain.values[name].value)
    # The numbers of the options stay in the direction of the variable itself.
    assert loss.objectives["do"].mean() == pytest.approx(-gain.objectives["do"].mean())
    assert loss.curves["x"]["do"].iloc[-1] < 0


def test_intervals_hold_the_truth_and_estimates_have_no_bias():
    exact, found, hits = unit_loss(0.5, 0.3), [], 0
    for seed in range(150):
        rng = np.random.default_rng(seed)
        x = stats.norm.ppf(stats.qmc.LatinHypercube(2, rng=rng).random(1000))
        benefits = np.column_stack([np.zeros(1000), 0.5 + x[:, 0] + 0.3 * x[:, 1]])
        item = value_of_one(x[:, 1], benefits, rng)
        found.append(item.value)
        hits += item.low <= exact <= item.high
        assert 0 <= item.value <= value_of_everything(benefits)
    assert hits / 150 > 0.89  # 95% less three standard errors
    assert np.mean(found) == pytest.approx(exact, abs=4 * np.std(found) / math.sqrt(150))


def test_curved_benefits_of_three_options():
    # The expectation over the grid is exact to many digits: a quadrature, not a simulation.
    grid = np.linspace(-8, 8, 200_001)
    weight = stats.norm.pdf(grid) * (grid[1] - grid[0])
    means = np.column_stack([0 * grid, np.sin(2 * grid) - 0.1, grid**2 - 1.2])
    exact = means.max(axis=1) @ weight - (weight @ means).max()
    rng = np.random.default_rng(1)
    x = stats.norm.ppf(stats.qmc.LatinHypercube(2, rng=rng).random(4000))
    noise = np.column_stack([np.zeros(4000), x[:, 1], 0.5 * x[:, 1]])
    curves = np.column_stack([0 * x[:, 0], np.sin(2 * x[:, 0]) - 0.1, x[:, 0] ** 2 - 1.2])
    item = value_of_one(x[:, 0], curves + noise, rng)
    assert item.value == pytest.approx(exact, rel=0.04)
    assert item.low <= exact <= item.high


def test_an_option_that_is_always_best_makes_knowledge_worthless(make):
    result = value(make(**CHOICE), overrides={"mu": 50})
    assert result.perfect == 0
    assert all(item.value == item.high == 0 for item in result.values.values())


def test_all_options_meet_the_same_futures(make):
    model = make(
        time={"stop": 1, "step": 0.25},
        constants={"act": 0, "x": 0},
        stocks={"s": {"initial": "x + act", "noise": "1"}},
        scenarios={"do": {"set": {"act": 1}}},
    )
    result = value(model, variable="s", uncertain={"x": STANDARD})
    difference = result.objectives["do"] - result.objectives["base"]
    assert difference.to_numpy() == pytest.approx(np.ones(2000))
    assert result.objectives["base"].std() == pytest.approx(math.sqrt(2), rel=0.06)
    assert result.perfect == pytest.approx(0, abs=1e-12)


def test_scenarios_go_before_overrides(make):
    result = value(make(**CHOICE), overrides={"act": 5, "mu": 0}, options=["do", "double"])
    assert result.objectives["double"].to_numpy() == pytest.approx(2 * result.objectives["do"])


def test_futures_in_which_an_option_fails_are_left_out(make):
    uncertain = {"x": {"min": -1, "max": 3}, "y": STANDARD}
    result = value(make(**CHOICE), variable="fragile", uncertain=uncertain, runs=1000)
    assert result.failed_runs == 250  # ln of a negative number, when acting
    assert len(result.objectives) == len(result.parameters) == 750
    with pytest.raises(SimulationError, match="0 of 1000 futures"):
        value(
            make(**CHOICE), variable="fragile", runs=1000, uncertain={"x": {"min": -3, "max": -1}}
        )


def test_mistakes_are_explained(make):
    model = make(**CHOICE)
    with pytest.raises(ModelError, match="unknown scenario 'no'"):
        value(model, options=["base", "no"])
    with pytest.raises(ModelError, match="'do' fixes the uncertain act"):
        value(model, uncertain={"act": STANDARD})
    with pytest.raises(ModelError, match="'z' is not a constant"):
        value(model, uncertain={"z": STANDARD})


def test_progress_grows_and_cancels(make):
    seen = []
    value(make(**CHOICE), progress=seen.append)
    assert seen == sorted(seen)
    assert seen[-1] == pytest.approx(1)

    def stop(fraction):
        raise Cancelled

    with pytest.raises(Cancelled):
        value(make(**CHOICE), progress=stop)


def test_processes_can_be_valued(make):
    model = make(
        time={"stop": 5, "step": 1},
        constants={"rate": 5, "price": 0},
        processes={"desk": {"arrivals": "rate", "stages": [{"name": "talk", "duration": 0.1}]}},
        auxiliaries={"profit": "price * (desk.arrived - 40)"},
        scenarios={"open": {"set": {"price": 1}}},
    )
    result = value(
        model, variable="profit", options=["base", "open"], runs=150,
        uncertain={"rate": {"min": 1, "max": 15}},
    )  # fmt: skip
    # Closed: 0. Open: arrivals - 40, zero on average; a rate of 8 decides between them, and
    # knowing it is worth E[max(0, 5 r - 40)] = 8.75.
    assert result.values["rate"].value == pytest.approx(8.75, abs=1.2)


def test_agents_can_be_valued(make):
    # Agents die independently at a constant rate, so exp(-10 rate) of them are left on average.
    death = {"from": "alive", "to": "dead", "rate": "rate"}
    model = make(
        time={"stop": 10, "step": 0.05, "save_step": 1},
        constants={"rate": 0.1, "on": 0},
        agents={
            "bug": {
                "count": 1000,
                "states": ["alive", "dead"],
                "initial_state": "alive",
                "transitions": [death],
            }
        },
        auxiliaries={"gain": "on * (bug_alive - 400)"},
        scenarios={"go": {"set": {"on": 1}}},
    )
    result = value(
        model, options=["base", "go"], uncertain={"rate": {"min": 0.02, "max": 0.2}}, runs=400
    )
    rates = np.linspace(0.02, 0.2, 100_001)
    benefit = 1000 * np.exp(-10 * rates) - 400
    exact = np.maximum(benefit, 0).mean() - max(benefit.mean(), 0)
    assert result.values["rate"].value == pytest.approx(exact, rel=0.03)
