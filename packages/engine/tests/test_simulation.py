"""Numerical behaviour, checked against closed-form solutions and hand calculations."""

import math

import numpy as np
import pytest

from stockflow.errors import Cancelled, ModelError, SimulationError
from stockflow.simulate import override_time, run, run_batch, run_scenarios, with_decisions

DECAY = {
    "time": {"start": 0, "stop": 10, "step": 0.1},
    "constants": {"rate": 0.3},
    "stocks": {"x": {"initial": 100, "outflows": ["loss"]}},
    "flows": {"loss": "rate * x"},
}


def signal(make, equation, stop):
    """Values of one equation at times 0, 1, 2, ..."""
    model = make(time={"start": 0, "stop": stop, "step": 1}, auxiliaries={"y": equation})
    return run(model).frame["y"].tolist()


@pytest.mark.parametrize(("method", "order"), [("euler", 1), ("heun", 2), ("rk4", 4)])
def test_methods_converge_at_their_order(make, method, order):
    model = make(**DECAY)
    errors = []
    for step in (0.2, 0.1):
        time = override_time(model.model.time, {"method": method, "step": step})
        errors.append(abs(run(model, time=time).frame["x"].iloc[-1] - 100 * math.exp(-3)))
    assert math.log2(errors[0] / errors[1]) == pytest.approx(order, abs=0.25)


def test_adaptive_method_is_accurate_with_a_coarse_step(make):
    model = make(**DECAY)
    time = override_time(model.model.time, {"method": "rk45", "step": 5})
    assert run(model, time=time).frame["x"].iloc[-1] == pytest.approx(100 * math.exp(-3), rel=1e-6)


def test_euler_matches_the_recurrence_exactly(make):
    frame = run(make(**DECAY)).frame
    assert frame["x"].to_numpy() == pytest.approx(100 * 0.97 ** np.arange(101))


def test_save_step_keeps_every_nth_row(make):
    model = make(**{**DECAY, "time": {"start": 0, "stop": 10, "step": 0.1, "save_step": 2}})
    frame = run(model).frame
    assert frame.index.tolist() == [0, 2, 4, 6, 8, 10]
    assert frame["x"].iloc[1] == pytest.approx(100 * 0.97**20)


@pytest.mark.parametrize("method", ["euler", "heun", "rk4", "rk45"])
def test_pulse_delivers_its_exact_area_with_every_method(make, method):
    model = make(
        time={"start": 0, "stop": 10, "step": 0.5, "method": method},
        stocks={"x": {"inflows": ["dose"]}},
        flows={"dose": "8 * pulse(3, 0) / time_step"},
    )
    x = run(model).frame["x"]
    assert x[3.0] == 0
    assert x[3.5] == pytest.approx(8)
    assert x.iloc[-1] == pytest.approx(8)


def test_test_inputs(make):
    assert signal(make, "step(5, 3)", 5) == [0, 0, 0, 5, 5, 5]
    assert signal(make, "pulse(2, 2)", 5) == [0, 0, 1, 1, 0, 0]
    assert signal(make, "ramp(2, 1, 4)", 6) == [0, 0, 2, 4, 6, 6, 6]
    assert signal(make, "pulse_train(1, 1, 3, 8)", 9) == [0, 1, 0, 0, 1, 0, 0, 1, 0, 0]


def test_delay_fixed_shifts_by_whole_steps(make):
    assert signal(make, "delay_fixed(time * 10, 2, -1)", 5) == [-1, -1, 0, 10, 20, 30]


def test_sample_if_true_holds_the_last_sample(make):
    values = signal(make, "sample_if_true(time == 2 or time == 4, time * 10, 7)", 6)
    assert values == [7, 7, 20, 20, 40, 40, 40]


def test_smooth_equals_its_definition(make):
    model = make(
        time={"start": 0, "stop": 20, "step": 0.5},
        auxiliaries={"signal": "10 + step(5, 2)", "y": "smooth(signal, 4)"},
        stocks={"level": {"initial": "signal", "net_flow": "(signal - level) / 4"}},
    )
    frame = run(model).frame
    assert frame["y"].to_numpy() == pytest.approx(frame["level"].to_numpy())


@pytest.mark.parametrize("function", ["delay1", "delay3"])
def test_material_delays_conserve_what_enters(make, function):
    model = make(
        time={"start": 0, "stop": 200, "step": 0.25},
        stocks={"total": {"inflows": ["out"]}},
        flows={"out": f"{function}(pulse(1, 4) * 25, 5)"},
    )
    assert run(model).frame["total"].iloc[-1] == pytest.approx(100, rel=1e-6)


def test_third_order_smooth_first_response(make):
    # Three Euler steps let a change through three stages: (dt / (T / 3)) ** 3.
    model = make(
        time={"start": 0, "stop": 3, "step": 0.25},
        auxiliaries={"y": "smooth3_i(3000 / 7, 18, 500)"},
    )
    y = run(model).frame["y"]
    assert y.iloc[2] == 500
    assert 500 - y.iloc[3] == pytest.approx((500 - 3000 / 7) * (0.25 / 6) ** 3)


def test_trend_recovers_a_growth_rate(make):
    model = make(
        time={"start": 0, "stop": 100, "step": 0.125},
        auxiliaries={"x": "exp(0.05 * time)", "y": "trend(x, 5, 0.05)"},
    )
    y = run(model).frame["y"]
    assert y.iloc[0] == pytest.approx(0.05)
    assert y.iloc[-1] == pytest.approx(0.05, rel=0.01)


def test_initial_freezes_and_active_initial_breaks_loops(make):
    model = make(
        time={"start": 0, "stop": 3, "step": 1},
        stocks={"x": {"initial": "start * 2", "net_flow": "1"}},
        auxiliaries={"start": "active_initial(x + 1, 5)", "first": "initial(x)"},
    )
    frame = run(model).frame
    assert frame["x"].tolist() == [10, 11, 12, 13]
    assert frame["first"].tolist() == [10, 10, 10, 10]
    assert frame["start"].tolist() == [11, 12, 13, 14]


def test_non_negative_stock_shares_what_is_left_and_conserves_mass(make):
    model = make(
        time={"start": 0, "stop": 5, "step": 1},
        stocks={
            "tank": {"initial": 10, "outflows": ["a", "b"], "non_negative": True},
            "bucket": {"inflows": ["a", "b"]},
        },
        flows={"a": "3", "b": "1"},
    )
    frame = run(model).frame
    assert frame["tank"].tolist() == [10, 6, 2, 0, 0, 0]
    assert (frame["tank"] + frame["bucket"]).tolist() == pytest.approx([10] * 6)
    assert frame["a"].tolist() == pytest.approx([3, 3, 1.5, 0, 0, 0])


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("linear", [0, 5, 20]), ("hold", [0, 0, 20]), ("extrapolate", [-10, 5, 40])],
)
def test_lookup_modes(make, mode, expected):
    model = make(
        time={"start": 0, "stop": 1, "step": 1},
        lookups={"f": {"points": [[0, 0], [1, 10], [2, 20]], "mode": mode}},
        auxiliaries={"a": "f(-1)", "b": "f(0.5)", "c": "f(4)"},
    )
    assert run(model).frame.iloc[0].tolist() == expected


def test_data_series_interpolate_in_time(make):
    model = make(
        time={"start": 0, "stop": 4, "step": 1},
        data={"d": {"times": [1, 3], "values": [10, 30]}},
    )
    assert run(model).frame["d"].tolist() == [10, 10, 20, 30, 30]


def test_arrays_expand_and_reduce(make):
    model = make(
        time={"start": 0, "stop": 1, "step": 1},
        dimensions={"r": ["n", "s"], "k": ["p", "q", "w"]},
        constants={"m": {"dims": ["r", "k"], "value": [[1, 2, 3], [4, 5, 6]]}},
        auxiliaries={
            "row": {"dims": ["r"], "equation": "sum(m[r, :])"},
            "column": {"dims": ["k"], "equation": "vmax(m[:, k])"},
            "all": "sum(m[:, :])",
            "product": "sum(m[n, :] * m[s, :])",
            "one": "m[s, q]",
        },
    )
    row = run(model).frame.iloc[0]
    assert [row["row[n]"], row["row[s]"]] == [6, 15]
    assert [row["column[p]"], row["column[q]"], row["column[w]"]] == [4, 5, 6]
    assert (row["all"], row["product"], row["one"]) == (21, 32, 5)


def test_noise_is_reproducible_and_depends_on_the_seed(make):
    model = make(auxiliaries={"y": "random_normal(-1, 1, 0, 1)", "z": "random_uniform(5, 6)"})
    first, again, other = (run(model, seed=s).frame for s in (1, 1, 2))
    assert first.equals(again)
    assert not first.equals(other)
    assert first["y"].between(-1, 1).all()
    assert first["z"].between(5, 6).all()


@pytest.mark.parametrize("method", ["euler", "heun", "rk4", "rk45", "stiff"])
def test_batch_matches_single_runs(make, method):
    up = "delay3(k * (1 if x < 15 and not (time > 8) else 0.5), 2) + d"
    down = "min(x, smooth(x * f(x), k)) + pulse_train(2, width, 5, 11) - k ** 2 / (1 + x)"
    model = make(
        time={"start": 0, "stop": 12, "step": 0.25, "method": method},
        dimensions={"r": ["n", "s"]},
        constants={"k": 2, "width": 3},
        lookups={"f": [[0, 1], [10, 2], [20, 0]]},
        data={"d": {"times": [0, 12], "values": [1, 5]}},
        stocks={
            "x": {
                "initial": "10 + k",
                "inflows": ["up"],
                "outflows": ["down"],
                "non_negative": True,
            }
        },
        flows={"up": up, "down": down},
        auxiliaries={
            "a": {"dims": ["r"], "equation": "xidz(k, k - 2, 9) + quantum(x, 0.5) + ramp(k, 1, 5)"},
            "held": "sample_if_true(time > k, x, 0) + delay_fixed(x, 1, 3) + (k > 1) - (x > 12)",
        },
    )
    values = np.array([1.0, 2.0, 3.5])
    outputs = model.outputs
    _, table = run_batch(model, {"k": values}, outputs)
    for index, k in enumerate(values):
        single = run(model, {"k": k}).frame[outputs].to_numpy()
        assert table[:, :, index] == pytest.approx(single, rel=1e-5, abs=1e-5)


def test_scenarios_and_overrides(make):
    model = make(**DECAY, scenarios={"fast": {"title": "Fast", "set": {"rate": 0.6}}})
    results = run_scenarios(model, None, {"rate": 0})
    assert [r.name for r in results] == ["base", "fast", "custom"]
    finals = [r.frame["x"].iloc[-1] for r in results]
    assert finals[2] == 100 > finals[0] > finals[1]
    with pytest.raises(ModelError, match="unknown scenario"):
        run_scenarios(model, ["nope"])
    with pytest.raises(ModelError, match="not a constant"):
        run(model, {"x": 1})


def test_numeric_failures_name_the_variable_and_time(make):
    model = make(
        time={"start": 0, "stop": 5, "step": 1}, auxiliaries={"bad": "1 / (3 - time)", "ok": "1"}
    )
    with pytest.raises(SimulationError, match=r"'bad' at time 3: division by zero"):
        run(model)
    growing = make(
        time={"start": 0, "stop": 2000, "step": 1},
        stocks={"x": {"initial": 1, "net_flow": "x * 9"}},
    )
    with pytest.raises(SimulationError, match="'x' is no longer a finite number"):
        run(growing)


def test_progress_can_cancel(make):
    def stop(fraction: float) -> None:
        if fraction > 0.5:
            raise Cancelled

    with pytest.raises(Cancelled):
        run(make(**DECAY), progress=stop)


@pytest.mark.parametrize("method", ["euler", "rk4"])
def test_decisions_change_constants_during_a_run(make, method):
    model = make(
        time={"stop": 10, "method": method},
        constants={"flow": {"value": 1, "unit": "litre"}},
        stocks={"x": {"initial": "flow", "net_flow": "flow"}},
        scenarios={"more": {"set": {"flow": 5}}},
    )
    changed = with_decisions(model, {"flow": [[4, 3], [6, 0]]}, {"flow": 2})
    frame = run(changed).frame
    assert frame["x"].tolist() == pytest.approx([2, 4, 6, 8, 10, 13, 16, 16, 16, 16, 16])
    assert frame["flow"].tolist() == [2, 2, 2, 2, 3, 3, 0, 0, 0, 0, 0]
    with pytest.raises(ModelError, match="not a constant without dimensions"):
        with_decisions(model, {"x": [[0, 1]]})
    with pytest.raises(ModelError, match="in order of time"):
        with_decisions(model, {"flow": [[5, 1], [2, 1]]})
