"""Tipping points compared with bifurcations that are known in closed form."""

import math
import time
from functools import partial

import numpy as np
import pytest

from stockflow import continuation, load
from stockflow.compiler import compile_model
from stockflow.errors import ModelError
from stockflow.symbolic import classify, equilibria

# Results must not depend on how busy the machine is. Tests of the limit itself pass `seconds`.
tipping_points = partial(continuation.tipping_points, seconds=120)


@pytest.fixture
def one(make):
    """A model with one stock, x."""

    def build(net_flow, initial=0.5, **constants):
        return make(constants=constants, stocks={"x": {"initial": initial, "net_flow": net_flow}})

    return build


def points(result, kind=None):
    return [p for p in result["points"] if kind is None or p["kind"] == kind]


def states(result, value, name="x"):
    """Stock and stability of each branch at one value of the constant, by interpolation."""
    found = []
    for branch in result["branches"]:
        p, x, how = branch["parameter"], branch["values"][name], branch["stability"]
        assert len(p) == len(x) == len(how)
        for i in range(len(p) - 1):
            if min(p[i], p[i + 1]) <= value < max(p[i], p[i + 1]):
                share = (value - p[i]) / (p[i + 1] - p[i])
                kinds = {how[i], how[i + 1]} - {"neutral"} or {"neutral"}
                found.append((x[i] + share * (x[i + 1] - x[i]), min(kinds)))
    return sorted(found)


# -- steady states without oscillation -----------------------------------------------------


def test_two_folds(one):
    """x' = r + x - x^3 / 3 turns back at x = -1 and x = 1, where r = 2/3 and -2/3."""
    result = tipping_points(one("r + x - x**3 / 3", r=0), "r", -1.5, 1.5)
    assert (result["parameter"], result["from"], result["to"]) == ("r", -1.5, 1.5)
    assert result["stocks"] == ["x"]
    assert result["complete"] is True
    assert result["cycles"] is None
    low, high = points(result)
    assert (low["kind"], high["kind"]) == ("fold", "fold")
    assert low["parameter"] == pytest.approx(-2 / 3, abs=1e-9)
    assert high["parameter"] == pytest.approx(2 / 3, abs=1e-9)
    assert low["values"]["x"] == pytest.approx(1, abs=1e-5)
    assert high["values"]["x"] == pytest.approx(-1, abs=1e-5)
    assert "Above 0.6667 the steady state is lost: the system jumps to another" in high["message"]
    assert "Below -0.6667" in low["message"]
    (branch,) = result["branches"]
    assert {branch["parameter"][0], branch["parameter"][-1]} == {-1.5, 1.5}
    # Every point of the curve solves the equation.
    x, r = np.array(branch["values"]["x"]), np.array(branch["parameter"])
    assert np.abs(r + x - x**3 / 3).max() < 1e-9
    assert [how for _, how in states(result, 0.01)] == ["stable", "unstable", "stable"]
    assert "Between -0.6667 and 0.6667 there are several stable" in result["message"]


def test_harvest_beyond_the_largest_yield(one):
    """A constant harvest h is sustainable up to g K / 4."""
    result = tipping_points(one("g * x * (1 - x / K) - h", 8, g=0.8, K=10, h=1), "h", 0, 4)
    (fold,) = points(result)
    assert fold["parameter"] == pytest.approx(2, abs=1e-9)
    assert fold["values"]["x"] == pytest.approx(5, abs=1e-4)
    assert "no other stable steady state" in fold["message"]


def test_proportional_harvest_is_transcritical(one):
    result = tipping_points(one("g * x * (1 - x) - h * x", g=1, h=0.2), "h", 0, 2)
    (branch,) = points(result)
    assert branch["kind"] == "branch"
    assert branch["parameter"] == pytest.approx(1, abs=1e-9)
    assert branch["values"]["x"] == pytest.approx(0, abs=1e-9)
    assert "meet and change roles" in branch["message"]
    assert "Below it, such as at 0.8, the system rests at x = 0.2" in branch["message"]
    assert states(result, 0.501) == [
        (pytest.approx(0, abs=1e-6), "unstable"),
        (pytest.approx(0.499, abs=1e-6), "stable"),
    ]
    assert states(result, 1.501) == [
        (pytest.approx(-0.501, abs=1e-6), "unstable"),
        (pytest.approx(0, abs=1e-6), "stable"),
    ]


@pytest.mark.parametrize(
    ("net_flow", "outer", "word"),
    [("r * x - x**3", "stable", "goes to one side"), ("r * x + x**3", "unstable", "moves away")],
)
def test_pitchfork(one, net_flow, outer, word):
    result = tipping_points(one(net_flow, r=0.7), "r", -1, 2)
    (branch,) = points(result)
    assert branch["kind"] == "branch"
    assert branch["parameter"] == pytest.approx(0, abs=1e-9)
    assert "becomes three" in branch["message"]
    assert word in branch["message"]
    found = states(result, 0.81 if outer == "stable" else -0.81)
    assert [x for x, _ in found] == pytest.approx([-0.9, 0, 0.9], abs=1e-3)
    assert [how for _, how in found][::2] == [outer, outer]


def test_epidemic_with_births(make):
    """The infection persists when R0 = b / (g + m) exceeds 1."""
    n, g, m = 1000, 0.1, 0.02
    model = make(
        constants={"N": n, "b": 0.5, "g": g, "m": m},
        stocks={
            "S": {"initial": "N - 1", "net_flow": "m * N - b * S * I / N - m * S"},
            "I": {"initial": 1, "net_flow": "b * S * I / N - (g + m) * I"},
        },
    )
    result = tipping_points(model, "b", 0.01, 1)
    (branch,) = points(result)
    assert branch["kind"] == "branch"
    assert branch["parameter"] == pytest.approx(g + m, abs=1e-8)
    assert branch["values"] == {
        "S": pytest.approx(n, abs=1e-4),
        "I": pytest.approx(0, abs=1e-4),
    }
    infected = [x for x in states(result, 0.4, "I") if x[1] == "stable"]
    assert infected == [(pytest.approx(m * n / (g + m) * (1 - (g + m) / 0.4), rel=1e-3), "stable")]


def test_a_total_may_depend_on_the_constant(make):
    """Nobody is born, so the total is the initial one; infection persists above N = g / b."""
    model = make(
        constants={"N": 1000, "b": 0.0005, "g": 0.1},
        stocks={
            "S": {"initial": "N - 1", "net_flow": "-b * S * I + g * I"},
            "I": {"initial": 1, "net_flow": "b * S * I - g * I"},
        },
    )
    result = tipping_points(model, "N", 50, 500)
    (branch,) = points(result)
    assert branch["parameter"] == pytest.approx(200, abs=1e-6)
    assert states(result, 300, "I")[1] == (pytest.approx(100, abs=1e-6), "stable")
    assert "A total never changes" in result["message"]


def test_lake_that_turns(make):
    """Folds of x' = a - s x + x^8 / (1 + x^8), found from the extremes of a(x)."""
    s = 0.8
    x = np.linspace(0.01, 3, 3_000_001)
    a = s * x - x**8 / (1 + x**8)
    turns = np.flatnonzero(np.diff(np.sign(np.diff(a)))) + 1
    model = make(
        constants={"a": 0.1, "s": s},
        stocks={"x": {"initial": 0.2, "net_flow": "a - s * x + x**8 / (1 + x**8)"}},
    )
    result = tipping_points(model, "a", 0, 1)
    found = sorted(points(result, "fold"), key=lambda p: p["values"]["x"])
    assert [p["parameter"] for p in found] == pytest.approx(
        [a[i] for i in turns if a[i] >= 0], abs=1e-9
    )
    assert "depends on its history" in result["message"]


def test_folds_at_the_kinks_of_a_lookup(make):
    """Straight pieces have no smooth fold: the curve turns at a corner of the table."""
    model = make(
        constants={"r": 0.1},
        lookups={"f": [[-3, -2.5], [-1, 1], [1, -1], [3, 2.5]]},
        stocks={"x": {"initial": 0, "net_flow": "r - f(x)"}},
    )
    low, high = points(tipping_points(model, "r", -2, 2))
    assert (low["kind"], high["kind"]) == ("fold", "fold")
    assert (low["parameter"], high["parameter"]) == (
        pytest.approx(-1, abs=1e-6),
        pytest.approx(1, abs=1e-6),
    )


def test_an_equation_that_jumps(one):
    result = tipping_points(one("p - x - 2 * (x > 1)", p=0.5), "p", 0, 5)
    assert points(result) == []
    assert len(result["branches"]) == 2
    assert "p = 1, 3 a steady state could not be followed" in result["message"]


def test_empty_stock_is_not_asked_about_negative_values(examples):
    """People per resource mean nothing below zero. Few people grow if births exceed deaths."""
    model = compile_model(load(examples / "carrying-capacity.yaml"))
    result = tipping_points(model, "maximum_birth_fraction", 0.016, 0.24)
    (branch,) = points(result)
    assert branch["parameter"] == pytest.approx(0.02, abs=1e-6)
    extinct = [how for x, how in states(result, 0.1, "population") if x < 1e-6]
    assert set(extinct) == {"saddle"}


def test_random_cubics_against_their_roots(one):
    rng = np.random.default_rng(4)
    for _ in range(6):
        a, b, c = (*(rng.normal(size=2) * 2).tolist(), -float(rng.uniform(0.3, 1.5)))
        result = tipping_points(
            one("p + a * x + b * x**2 + c * x**3", 0.3, p=0.2, a=a, b=b, c=c), "p", -3.1, 2.7
        )
        roots = [r.real for r in np.roots([3 * c, 2 * b, a]) if abs(r.imag) < 1e-12]
        folds = sorted(-(a * x + b * x**2 + c * x**3) for x in roots)
        expected = [p for p in folds if -3.1 < p < 2.7]
        assert [p["parameter"] for p in points(result)] == pytest.approx(expected, abs=1e-8)
        for p in rng.uniform(-3.1, 2.7, 4):
            true = sorted(r.real for r in np.roots([c, b, a, p]) if abs(r.imag) < 1e-9)
            assert [x for x, _ in states(result, p)] == pytest.approx(true, abs=0.02)


def test_agrees_with_equilibria(examples):
    """Single values find a part of what the curves show, with the same stability."""
    model = compile_model(load(examples / "shallow-lake.yaml"))
    result = tipping_points(model, "loss_rate", 0.1, 1.2)
    for value in (0.3, 0.6, 1.0):
        found = states(result, value, "phosphorus")
        for point in equilibria(model, {"loss_rate": value})["points"]:
            here = point["values"]["phosphorus"]
            nearest = min(found, key=lambda state, here=here: abs(state[0] - here))
            assert nearest == (pytest.approx(here, rel=0.01), point["stability"])
        x = np.linspace(0, 12, 200_001)
        net = 0.05 + x**8 / (1 + x**8) - value * x
        assert len(found) == np.count_nonzero(np.diff(np.sign(net)))


# -- oscillations --------------------------------------------------------------------------


@pytest.fixture
def brusselator(make):
    return make(
        time={"stop": 50, "step": 0.01, "method": "rk4"},
        constants={"a": 1, "b": 3},
        stocks={
            "x": {"initial": 1, "net_flow": "a + x**2 * y - (b + 1) * x"},
            "y": {"initial": 1, "net_flow": "b * x - x**2 * y"},
        },
    )


def test_brusselator(brusselator):
    """The steady state (a, b / a) starts to oscillate at b = 1 + a^2 with a frequency of a."""
    from scipy.integrate import solve_ivp

    result = tipping_points(brusselator, "b", 0.5, 4, seconds=40)
    (hopf,) = points(result)
    assert hopf["kind"] == "hopf"
    assert hopf["parameter"] == pytest.approx(2, abs=1e-9)
    assert hopf["values"] == {"x": pytest.approx(1), "y": pytest.approx(2)}
    assert "near 6.283" in hopf["message"]
    cycles = result["cycles"]
    assert cycles["parameter"] == sorted(cycles["parameter"])
    assert 2 < min(cycles["parameter"]) < 2.05
    for index in (3, 12, -1):
        b = cycles["parameter"][index]

        def flow(t, u, b=b):
            x, y = u
            return [1 + x * x * y - (b + 1) * x, b * x - x * x * y]

        run = solve_ivp(flow, (0, 500), [1.2, b], rtol=1e-9, atol=1e-10, dense_output=True)
        x, y = run.sol(np.linspace(450, 500, 100_001))
        for name, values in (("x", x), ("y", y)):
            assert cycles["low"][name][index] == pytest.approx(values.min(), rel=2e-3)
            assert cycles["high"][name][index] == pytest.approx(values.max(), rel=2e-3)


def test_overrides_move_the_hopf_point(brusselator):
    result = tipping_points(brusselator, "b", 1, 8, {"a": 2, "b": 77}, cycles=False)
    (hopf,) = points(result)
    assert hopf["parameter"] == pytest.approx(5, abs=1e-9)
    assert result["cycles"] is None


def test_oscillation_beside_a_stable_state(make):
    """In polar form r' = p r + r^3 - r^5: a cycle of radius^2 (1 + sqrt(1 + 4 p)) / 2."""
    square = "(x**2 + y**2)"
    model = make(
        time={"stop": 50, "step": 0.01, "method": "rk4"},
        constants={"p": -0.1},
        stocks={
            "x": {"initial": 1, "net_flow": f"p*x - y + {square}*x - {square}**2 * x"},
            "y": {"initial": 0, "net_flow": f"x + p*y + {square}*y - {square}**2 * y"},
        },
    )
    result = tipping_points(model, "p", -0.5, 0.5, seconds=40)
    (hopf,) = points(result)
    assert hopf["parameter"] == pytest.approx(0, abs=1e-9)
    cycles = result["cycles"]
    assert min(cycles["parameter"]) < -0.01
    for p, high in zip(cycles["parameter"], cycles["high"]["x"], strict=True):
        assert high == pytest.approx(math.sqrt((1 + math.sqrt(1 + 4 * p)) / 2), rel=1e-3)
    assert "next to a stable steady state" in result["message"]


def test_delay_that_destabilises(make):
    """x' = k x (1 - smooth3(x, 3)): w = tan(30 deg) and k = w (1 + w^2)^1.5 = 8/9 at the onset."""
    model = make(
        time={"stop": 50, "step": 0.05, "method": "rk4"},
        constants={"k": 0.1},
        stocks={"x": {"initial": 0.2, "net_flow": "k * x * (1 - smooth3(x, 3))"}},
    )
    result = tipping_points(model, "k", 0.05, 2, cycles=False)
    assert result["stocks"] == ["x"]  # hidden stocks are not shown
    (hopf,) = points(result, "hopf")
    assert hopf["parameter"] == pytest.approx(8 / 9, abs=1e-6)
    assert f"near {2 * math.pi / math.tan(math.pi / 6):.4g}" in hopf["message"]


def test_centres_are_not_tipping_points(make):
    """Lotka-Volterra swings for ever at every value: neutral, not a Hopf point."""
    model = make(
        time={"stop": 20, "step": 0.01, "method": "rk4"},
        constants={"a": 1, "b": 1},
        stocks={
            "x": {"initial": 2, "net_flow": "a * x - b * x * y"},
            "y": {"initial": 1, "net_flow": "x * y - y"},
        },
    )
    result = tipping_points(model, "a", 0.5, 2)
    assert points(result) == []
    assert {b["stability"][3] for b in result["branches"]} == {"neutral", "saddle"}
    assert "No tipping point" in result["message"]


# -- limits --------------------------------------------------------------------------------


def test_time_limit(brusselator):
    begin = time.monotonic()
    result = tipping_points(brusselator, "b", 0.5, 4, seconds=0.3)
    assert time.monotonic() - begin < 3
    assert result["complete"] is False
    assert "time limit" in result["message"]


def test_no_steady_state(one):
    result = tipping_points(one("p", p=0.5), "p", 0.1, 1)
    assert (result["branches"], result["points"]) == ([], [])
    assert "No steady state was found" in result["message"]


def test_lines_of_steady_states(make):
    model = make(
        constants={"b": 0.5, "g": 0.1},
        stocks={
            "S": {"initial": 99, "net_flow": "-b * S * I / 100"},
            "I": {"initial": 1, "net_flow": "b * S * I / 100 - g * I"},
            "R": {"initial": 0, "net_flow": "g * I"},
        },
    )
    assert "not isolated" in tipping_points(model, "b", 0.05, 1)["message"]


@pytest.mark.parametrize(
    ("net", "reason"),
    [
        ("p + time - x", "time"),
        ("p + random_normal(0, 1, 0, 1) - x", "random"),
        ("p + series - x", "data series"),
        ("p + delay_fixed(x, 2, 0) - x", "delay_fixed"),
    ],
)
def test_refusals(make, net, reason):
    model = make(
        constants={"p": 1},
        stocks={"x": {"initial": 1, "net_flow": net}},
        data={"series": {"times": [0, 1], "values": [1, 2]}},
    )
    with pytest.raises(ModelError, match=reason):
        tipping_points(model, "p", 0, 1)


def test_rules_noise_and_agents_are_refused(make, examples):
    stock = {"initial": 1, "net_flow": "p - x"}
    rule = make(
        constants={"p": 1},
        stocks={"x": stock},
        rules={"act": {"when": "x > 2", "set": {"p": "0"}}},
    )
    with pytest.raises(ModelError, match="no steady state"):
        tipping_points(rule, "p", 0, 1)
    with pytest.raises(ModelError, match="noise"):
        tipping_points(make(constants={"p": 1}, stocks={"x": {**stock, "noise": "1"}}), "p", 0, 1)
    with pytest.raises(ModelError, match="agents or processes"):
        tipping_points(compile_model(load(examples / "clinic.yaml")), "doctors", 1, 5)


def test_constants_that_do_not_matter(one, make):
    model = one("a - x", "start", a=1, start=2, idle=3)
    with pytest.raises(ModelError, match="acts on no stock"):
        tipping_points(model, "idle", 0, 1)
    with pytest.raises(ModelError, match="only sets where the stocks start"):
        tipping_points(model, "start", 0, 1)
    for name in ("x", "nothing"):
        with pytest.raises(ModelError, match="not a constant"):
            tipping_points(model, name, 0, 1)
    with pytest.raises(ModelError, match="two finite numbers"):
        tipping_points(model, "a", 1, 1)
    with pytest.raises(ModelError, match="two finite numbers"):
        tipping_points(model, "a", 0, math.inf)
    with pytest.raises(ModelError, match="'wrong' is not a constant"):
        tipping_points(model, "a", 0, 1, {"wrong": 1})
    array = make(
        dimensions={"r": ["n", "s"]},
        constants={"k": {"dims": ["r"], "value": [1, 2]}},
        stocks={"x": {"dims": ["r"], "initial": 1, "net_flow": "k[r] - x[r]"}},
    )
    with pytest.raises(ModelError, match="Give an element"):
        tipping_points(array, "k", 0, 1)
    (branch,) = tipping_points(array, "k[n]", 0.5, 1.5)["branches"]
    assert branch["values"]["x[n]"] == pytest.approx(branch["parameter"])
    assert set(branch["values"]["x[s]"]) == {2.0}


def test_classify():
    values, stability = classify(np.array([-1.0, 1e-12, 2 + 1j, 2 - 1j]), 1e-9)
    assert stability == "saddle"
    assert values == [2 + 1j, 2 - 1j, 0, -1]
    assert classify(np.array([-1.0, -2.0]), 1e-9)[1] == "stable"
    assert classify(np.array([1.0]), 1e-9)[1] == "unstable"
    assert classify(np.array([1e-12, -1.0]), 1e-9)[1] == "neutral"
