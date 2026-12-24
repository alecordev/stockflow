"""Machine code gives the numbers of the Python version, and hands over where Python would fail."""

import math

import numpy as np
import pytest

from stockflow import simulate
from stockflow.errors import SimulationError
from stockflow.expressions import FUNCTIONS
from stockflow.simulate import run, run_batch

METHODS = ["euler", "heun", "rk4", "rk45", "stiff"]
# Every function, with arguments that move through its interesting ranges as x goes from -6 to 6.
CASES = {
    "abs": "abs(x)",
    "sqrt": "sqrt(abs(x))",
    "exp": "exp(x)",
    "ln": "ln(x ** 2 + 1)",
    "log10": "log10(x ** 2 + 1)",
    "sin": "sin(x)",
    "cos": "cos(x)",
    "tan": "tan(x / 5)",
    "arcsin": "arcsin(x / 7)",
    "arccos": "arccos(x / 7)",
    "arctan": "arctan(x)",
    "floor": "floor(x)",
    "integer": "integer(x)",
    "min": "min(x, 2, time)",
    "max": "max(x, -2, 1 - x)",
    "mod": "mod(x, 1.75) + x % -1.75",
    "quantum": "quantum(x, 0.7) + quantum(x, 0)",
    "zidz": "zidz(x, x - 1)",
    "xidz": "xidz(x, x - 1, 7)",
    "if_then_else": "if_then_else(x > 0, 1 / x, x)",
    "step": "step(x, 3)",
    "pulse": "pulse(2, 3) + pulse(5, 0)",
    "pulse_train": "pulse_train(1, 0.5, 2, 8) + pulse_train(1, 1, 0, 6)",
    "ramp": "ramp(2, 3, 7)",
    "operators": "-x + +x * 2 - x / 3 + (x + 7) ** 1.5",
    "logic": "(x > 0 and x < 3) + (x < -3 or not x > 1) * 2 + (-1 < x <= 1) * 4 + (x != 0)",
    "lazy": "(1 / x if x != 0 else 5) + (x == 0 or 1 / x > 0) + (x != 0 and 1 / x > 0.5)",
    "linear": "f_linear(x)",
    "hold": "f_hold(x)",
    "extrapolate": "f_extrapolate(x)",
    "single": "f_single(x)",
    "latch": "latch(x > 1, x < -1, 2)",
    "array": "sum(k[:] * x) + prod(k[:]) + vmin(k[:]) + vmax(k[:])",
}


@pytest.fixture
def compare(monkeypatch):
    """Run in Python and as machine code; return both frames, hidden variables included."""

    def both(model, **options):
        frames = []
        for native in (False, True):
            monkeypatch.setattr(simulate, "_compile_pays", lambda *_, native=native: native)
            frames.append(run(model, include_hidden=True, **options).frame)
        assert not model.native.failed
        return frames

    return both


def test_every_function_gives_the_same_number(make, compare):
    assert FUNCTIONS.keys() <= CASES.keys()
    points = [[-4, 1], [-1, 5], [-1, 6], [2, 0], [4, 3]]
    model = make(
        time={"start": 0, "stop": 12, "step": 0.125, "method": "rk4"},
        dimensions={"r": [f"e{i}" for i in range(9)]},
        constants={"k": {"dims": ["r"], "value": [0.5 + i / 9 for i in range(9)]}},
        lookups={
            **{f"f_{m}": {"points": points, "mode": m} for m in ("linear", "hold", "extrapolate")},
            "f_single": [[0, 4]],
        },
        stocks={"x": {"initial": -6, "net_flow": "1"}},
        auxiliaries={f"y_{name}": text for name, text in CASES.items()},
    )
    expected, found = compare(model)
    for name in expected:
        assert found[name].to_numpy() == pytest.approx(expected[name].to_numpy(), rel=1e-13), name


def test_every_function_in_an_expression_of_an_agent(make, compare):
    cases = {k: v for k, v in CASES.items() if k not in ("latch", "array")}
    points = [[-4, 1], [-1, 5], [-1, 6], [2, 0], [4, 3]]
    model = make(
        time={"stop": 12, "step": 0.125},
        lookups={
            **{f"f_{m}": {"points": points, "mode": m} for m in ("linear", "hold", "extrapolate")},
            "f_single": [[0, 4]],
        },
        agents={
            "g": {
                "count": 3,
                "attributes": {
                    "x": {"initial": "index / 3 - 6", "rate": 1},
                    **{f"y_{k}": {"initial": 0, "next": v} for k, v in cases.items()},
                },
            }
        },
    )
    expected, found = compare(model)
    assert model.native.groups is not None
    np.testing.assert_allclose(found, expected, rtol=1e-12, atol=1e-12)


@pytest.mark.parametrize("method", METHODS)
def test_memory_noise_and_limits_give_the_same_numbers(make, compare, method):
    model = make(
        time={"start": 1, "stop": 21, "step": 0.25, "save_step": 0.5, "method": method},
        constants={"wait": 1.5},
        data={"d": {"times": [1, 8, 21], "values": [1, 5, 2]}},
        stocks={
            "x": {"initial": 5, "inflows": ["up"], "outflows": ["down"], "non_negative": True},
            "w": {"initial": 1, "net_flow": "-0.1 * w", "noise": "0.2 * w"},
        },
        flows={"up": "d", "down": "random_uniform(0, 9) + delay_fixed(up, wait, 2)"},
        auxiliaries={
            "a": "sample_if_true(mod(time, 3) < 1, x, 7) + smooth3(x, 2) + trend(x, 3, 0)",
            "b": "random_normal(-3, 3, 0, 1) + random_exponential(2) + initial(x) + delay1(d, 2)",
        },
    )
    expected, found = compare(model)
    assert np.allclose(found, expected, rtol=1e-9, atol=1e-9)
    assert found["x"].min() >= 0


def test_single_runs_report_errors_that_ieee_arithmetic_would_hide(make, monkeypatch):
    model = make(
        time={"stop": 10}, auxiliaries={"hidden": "1 / (time - 5)", "shown": "min(hidden, 1)"}
    )
    monkeypatch.setattr(simulate, "_compile_pays", lambda *_: True)
    with pytest.raises(SimulationError, match="'hidden' at time 5: division by zero"):
        run(model)


def test_batches_mark_failed_runs_and_keep_the_others(make):
    model = make(
        time={"stop": 5, "method": "rk45"},
        constants={"k": 1},
        stocks={"x": {"initial": 1, "net_flow": "-ln(k) * x"}},
    )
    _, table = run_batch(model, {"k": np.array([1.0, -1.0, math.e])}, ["x"])
    assert table[-1, 0, 0] == 1
    assert np.isnan(table[-1, 0, 1])
    assert table[-1, 0, 2] == pytest.approx(math.exp(-5), rel=1e-5)


def test_fixed_delays_may_differ_between_runs(make):
    model = make(
        time={"stop": 10, "step": 0.5},
        constants={"wait": 1},
        auxiliaries={"y": "delay_fixed(time, wait, -1)"},
    )
    _, table = run_batch(model, {"wait": np.array([1.0, 4.0])}, ["y"])
    assert table[-1, 0].tolist() == [9, 6]
    assert table[2, 0].tolist() == [0, -1]


def test_many_runs_use_threads_and_keep_their_places(make):
    model = make(
        time={"stop": 1, "step": 0.01, "method": "rk4"},
        constants={"k": 1},
        stocks={"x": {"initial": 1, "net_flow": "-k * x"}},
    )
    k = np.linspace(0, 3, 501)
    reports: list[float] = []
    times, table = run_batch(model, {"k": k}, ["x"], progress=reports.append)
    assert table[:, 0] == pytest.approx(np.exp(-np.outer(times, k)), rel=1e-7)
    assert reports[-1] == 1
    assert reports == sorted(reports)


@pytest.mark.parametrize("native", [False, True])
def test_stiff_method_on_reference_problems(make, monkeypatch, native):
    monkeypatch.setattr(simulate, "_compile_pays", lambda *_: native)
    robertson = make(
        time={"stop": 1000, "step": 10, "method": "stiff"},
        stocks={
            "a": {"initial": 1, "net_flow": "-0.04 * a + 1e4 * b * c"},
            "b": {"initial": 0, "net_flow": "0.04 * a - 1e4 * b * c - 3e7 * b ** 2"},
            "c": {"initial": 0, "net_flow": "3e7 * b ** 2"},
        },
    )
    final = run(robertson).frame.iloc[-1]
    # SciPy, Radau, relative tolerance 1e-10
    assert final.tolist() == pytest.approx([0.336874531, 2.01370232e-6, 0.663123456], rel=1e-6)
    assert final.sum() == pytest.approx(1)

    fast = make(
        time={"stop": 2, "step": 0.5, "method": "stiff"},
        stocks={"y": {"initial": 0, "net_flow": "-1e6 * (y - cos(time))"}},
    )
    frame = run(fast).frame["y"]
    assert frame.to_numpy()[1:] == pytest.approx(np.cos(frame.index[1:]), abs=1e-5)


def test_large_arrays(make):
    """400 regions share one total; the sum once nested too deeply to compile."""
    regions = [f"r{i}" for i in range(400)]
    model = make(
        time={"stop": 20, "step": 0.1, "method": "rk4"},
        dimensions={"r": regions},
        constants={"growth": 0.1, "capacity": 4000},
        stocks={"x": {"dims": ["r"], "initial": 1, "inflows": ["births"]}},
        flows={"births": {"dims": ["r"], "equation": "growth * x[r] * (1 - sum(x[:]) / capacity)"}},
    )
    final = run(model).frame.iloc[-1]
    # All regions together follow the logistic curve from 400 to 4000.
    total = 4000 / (1 + 9 * math.exp(-0.1 * 20))
    assert final["x[r0]"] * 400 == pytest.approx(total, rel=1e-6)
    assert sum(name.startswith("#total") for name in model.nodes) == 1


def test_random_disturbance_follows_the_law_of_geometric_brownian_motion(make):
    model = make(
        time={"stop": 1, "step": 0.01, "save_step": 1},
        constants={"drift": 0.1, "volatility": 0.4},
        stocks={"x": {"initial": 1, "net_flow": "drift * x", "noise": "volatility * x"}},
    )
    runs = 40_000
    _, table = run_batch(model, {"drift": np.full(runs, 0.1)}, ["x"])
    logs = np.log(table[-1, 0])
    error = 0.4 / math.sqrt(runs)
    assert logs.mean() == pytest.approx(0.1 - 0.4**2 / 2, abs=4 * error)
    assert logs.std() == pytest.approx(0.4, rel=0.02)
    assert run(model, {"volatility": 0}).frame["x"].iloc[-1] == pytest.approx(1.001**100)
