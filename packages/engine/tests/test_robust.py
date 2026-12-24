"""Cases in which a run, a search or a chart once failed or gave a wrong answer."""

from typing import Any

import numpy as np
import pytest

from stockflow import charts as drawing
from stockflow import compile_model, run
from stockflow.analysis import run_sensitivity
from stockflow.compiler import CompiledModel
from stockflow.continuation import tipping_points
from stockflow.decisions import run_calibration, run_policy, run_tests
from stockflow.errors import SimulationError
from stockflow.loader import build_model
from stockflow.results import _numbers, from_sensitivity
from stockflow.schema import TimeSpec
from stockflow.simulate import run_batch


def compiled(**document: Any) -> CompiledModel:
    return compile_model(build_model({"name": "case", **document}))


@pytest.mark.parametrize(
    ("rate", "initial", "expected"),
    [("-10 * ln(x)", 5, 1.0), ("-x ** 3", 100, 1 / np.sqrt(1e-4 + 10))],
)
def test_rk45_shortens_a_step_whose_trial_values_fail(
    rate: str, initial: float, expected: float
) -> None:
    model = compiled(
        time={"stop": 5, "step": 1, "method": "rk45"},
        constants={"k": 1},
        stocks={"x": {"initial": initial, "net_flow": f"k * ({rate})"}},
    )
    assert run(model).frame["x"].iloc[-1] == pytest.approx(expected, rel=1e-5)
    _, values = run_batch(model, {"k": np.array([1.0, 1.0])}, ["x"])
    assert values[-1, 0] == pytest.approx([expected] * 2, rel=1e-5)


def test_rk45_still_names_a_real_failure() -> None:
    model = compiled(
        time={"stop": 5, "step": 1, "method": "rk45"},
        constants={"k": 1},
        stocks={"x": {"initial": 2, "net_flow": "-k + 0 * ln(x)"}},
    )
    with pytest.raises(SimulationError, match=r"'x' at time [12]"):
        run(model)
    _, values = run_batch(model, {"k": np.array([1.0, 0.1])}, ["x"])
    assert np.isnan(values[-1, 0, 0])
    assert values[-1, 0, 1] == pytest.approx(1.5)


def test_a_delay_that_never_ends_needs_no_more_memory_than_the_run() -> None:
    model = compiled(
        time={"stop": 10, "step": 0.01},
        constants={"never": 1e9},
        stocks={"x": {"initial": 1, "net_flow": "1"}},
        auxiliaries={"late": "delay_fixed(x, never, 7)"},
    )
    assert run(model).frame["late"].iloc[-1] == 7
    _, values = run_batch(model, {"never": np.array([1e9, 10, 9.99])}, ["late"])
    assert values[-1, 0] == pytest.approx([7, 1, 1.01])


def test_searches_say_at_once_that_the_model_cannot_run() -> None:
    model = compiled(
        time={"stop": 4},
        constants={"a": 0},
        stocks={"x": {"initial": 1, "net_flow": "0.1 / a"}},
        data={"seen": {"times": [1, 2], "values": [1.1, 1.2]}},
        calibration={
            "main": {
                "observations": [{"variable": "x", "data": "seen"}],
                "parameters": {"a": {"min": 0.5, "max": 2}},
            }
        },
        policies={
            "main": {
                "objectives": [{"variable": "x", "goal": "maximize"}],
                "parameters": {"a": [0.5, 2]},
            }
        },
    )
    seen: list[float] = []
    with pytest.raises(SimulationError, match="division by zero"):
        run_calibration(model, model.model.calibration["main"], progress=seen.append)
    with pytest.raises(SimulationError, match="division by zero"):
        run_policy(model, model.model.policies["main"], progress=seen.append)
    assert not seen


def test_tests_of_a_model_with_scenarios_but_no_constants() -> None:
    model = compiled(
        time={"stop": 5, "step": 0.001},
        stocks={"x": {"initial": 1, "net_flow": "-x / 2"}},
        scenarios={"s": {"title": "S"}},
        tests={"falls": {"check": "x <= 1"}},
    )
    assert run_tests(model).failed == 0


@pytest.mark.parametrize(("step", "save"), [(0.1, 0.3), (0.1, 0.7), (0.05, 0.3), (0.01, 0.1)])
def test_saved_times_are_those_of_the_simulation(step: float, save: float) -> None:
    span = TimeSpec(stop=2.1 if save != 0.1 else 2, step=step, save_step=save)
    assert span.saved_times.tolist() == [
        n * step for n in range(0, span.steps + 1, span.save_every)
    ]
    model = compiled(
        time={"stop": span.stop, "step": step, "save_step": save},
        stocks={"x": {"initial": 1, "net_flow": "0"}},
        auxiliaries={"flag": "1 if time > 0.9 else 0"},
        tests={"same": {"check": "flag == (1 if time > 0.9 else 0)"}},
    )
    assert run_tests(model).tests[0].passed


@pytest.mark.parametrize("span", [(-1.0, 1.0), (-0.7, 1.3), (-2.0, 0.5)])
@pytest.mark.parametrize("initial", [0.5, 0.1, 1.0])
def test_a_pitchfork_is_one_change(span: tuple[float, float], initial: float) -> None:
    model = compiled(
        constants={"r": 0.5}, stocks={"x": {"initial": initial, "net_flow": "r * x - x ** 3"}}
    )
    found = tipping_points(model, "r", *span, seconds=60)
    assert [p["kind"] for p in found["points"]] == ["branch"]
    assert found["points"][0]["parameter"] == pytest.approx(0, abs=1e-6)


def test_numbers_for_json() -> None:
    found = _numbers(np.array([1.5, np.nan, np.inf, -2]))
    assert found == [1.5, None, None, -2.0]
    assert type(found[0]) is float


def test_bands_of_long_runs_are_thinned() -> None:
    model = compiled(
        time={"stop": 100, "step": 0.01},
        constants={"k": 0.1},
        stocks={"x": {"initial": 1, "net_flow": "k * x * (1 - x / 9)"}},
        sensitivity={
            "main": {
                "runs": 20,
                "outputs": ["x"],
                "parameters": {"k": {"distribution": "uniform", "min": 0.05, "max": 0.2}},
            }
        },
    )
    output = from_sensitivity(model, run_sensitivity(model, model.model.sensitivity["main"]))
    panel = drawing.build_figures(output)[0].panels[0]
    assert len(panel.series[0].x) <= drawing.MAX_POINTS
    assert all(len(low) == len(panel.series[0].x) for _, low, _, _ in panel.bands)
