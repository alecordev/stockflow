"""Loop dominance and causes, compared with theory."""

import math

import numpy as np
import pytest

from stockflow import dominance
from stockflow.compiler import compile_model
from stockflow.dominance import causes, loop_scores
from stockflow.errors import ModelError
from stockflow.loader import load
from stockflow.schema import TimeSpec
from stockflow.simulate import run


@pytest.fixture
def logistic(make):
    return make(
        time={"stop": 20, "step": 0.05, "method": "rk4"},
        constants={"r": 0.5, "K": 100},
        stocks={"N": {"initial": 1, "inflows": ["births"], "outflows": ["deaths"]}},
        flows={"births": "r * N", "deaths": "r * N * N / K"},
    )


def by_nodes(result):
    return {tuple(loop["nodes"]): loop for loop in result["loops"]}


def test_logistic_growth_shifts_at_half_the_capacity(logistic):
    result = loop_scores(logistic, max_points=401)
    assert result["complete"]
    loops = by_nodes(result)
    growth, limit = loops["N", "births"], loops["N", "deaths"]
    assert (growth["polarity"], limit["polarity"]) == ("R", "B")
    up, down = np.array(growth["scores"]), np.array(limit["scores"])
    np.testing.assert_allclose(up - down, 1)
    n = run(logistic).frame["N"].to_numpy()
    # Between two steps, births and deaths change in the ratio 1 : 2 N / K.
    middle = (n[1:] + n[:-1]) / 2
    np.testing.assert_allclose(up[1:], 1 / (1 + 2 * middle / 100), rtol=1e-6)
    shift = int((up < -down).argmax())
    assert middle[shift - 2] < 50 < middle[shift - 1]
    assert growth["share"] == pytest.approx(up.mean())


def test_one_net_flow_changes_polarity(make):
    model = make(
        time={"stop": 20, "step": 0.05, "method": "rk4"},
        stocks={"N": {"initial": 1, "net_flow": "0.5 * N * (1 - N / 100)"}},
    )
    (loop,) = loop_scores(model, max_points=401)["loops"]
    assert (loop["nodes"], loop["polarity"]) == (["N"], "?")
    n = run(model).frame["N"].to_numpy()
    middle = (n[1:] + n[:-1]) / 2
    np.testing.assert_allclose(loop["scores"][1:], np.where(middle < 50, 1, -1))


def test_separate_groups_are_not_compared(make):
    """The only loop of a group always has a share of 1."""
    model = make(
        time={"stop": 5, "step": 0.1},
        stocks={
            "x": {"initial": 1, "net_flow": "v"},
            "v": {"initial": 0, "net_flow": "-x"},
            "z": {"initial": 1, "net_flow": "0.1 * z"},
        },
    )
    loops = by_nodes(loop_scores(model))
    assert loops["v", "x"]["polarity"] == "B"
    assert loops[("z",)]["polarity"] == "R"
    np.testing.assert_allclose(loops[("z",)]["scores"], 1)


def test_shares_of_a_group_add_up_to_one(examples):
    model = compile_model(load(examples / "predator-prey.yaml"))
    result = loop_scores(model, max_points=50)
    assert len(result["loops"]) == 5
    assert len(result["time"]["values"]) == 50
    total = np.sum([np.abs(loop["scores"]) for loop in result["loops"]], axis=0)
    np.testing.assert_allclose(total, 1)
    shares = [loop["share"] for loop in result["loops"]]
    assert shares == sorted(shares, reverse=True)


def test_hidden_nodes_are_collapsed(make):
    model = make(
        time={"stop": 40, "step": 0.125, "method": "rk4"},
        stocks={"x": {"initial": 0, "inflows": ["order"]}},
        flows={"order": "(100 - seen) / 4"},
        auxiliaries={"seen": "smooth3(x, 2)"},
    )
    loops = by_nodes(loop_scores(model))
    assert loops["x", "seen", "order"]["polarity"] == "B"
    assert loops[("seen",)]["polarity"] == "B"  # the averages inside smooth3
    assert not any("#" in n for nodes in loops for n in nodes)


def test_fixed_delay(make):
    model = make(
        time={"stop": 30, "step": 0.25},
        stocks={"x": {"initial": 1, "inflows": ["back"]}},
        flows={"back": "0.1 * delay_fixed(x, 2, 0.5)"},
    )
    assert by_nodes(loop_scores(model))["x", "back"]["polarity"] == "R"
    history = dominance._History(model, None, None, None)
    (hidden,) = model.ids("discrete")
    np.testing.assert_allclose(0.1 * history.values[hidden], run(model).frame["back"])


def test_noise_of_the_run_is_reconstructed(make):
    model = make(
        time={"stop": 10, "step": 0.5, "save_step": 1},
        auxiliaries={"z": "random_normal(-9, 9, 0, 1)"},
    )
    history = dominance._History(model, None, None, 7)
    (hidden,) = model.ids("noise")
    np.testing.assert_allclose(history.values[hidden][::2], run(model, seed=7).frame["z"])


def test_model_at_rest_has_no_active_loop(logistic):
    result = loop_scores(logistic, {"r": 0})
    assert all(loop["share"] == 0 for loop in result["loops"])
    assert loop_scores(logistic, time=TimeSpec(stop=10, step=1))["time"]["values"][-1] == 10


def test_many_loops_keep_the_strong_ones(make, monkeypatch):
    """Twelve stocks that all influence each other have far more loops than can be listed."""
    n = 12

    def net(i):
        weights = {j: 5.0 if j == (i + 1) % n else 0.01 for j in range(n) if j != i}
        return " + ".join(f"{w} * s{j}" for j, w in weights.items())

    model = make(
        time={"stop": 2, "step": 0.1},
        stocks={f"s{i}": {"initial": i + 1, "net_flow": net(i)} for i in range(n)},
    )
    monkeypatch.setattr(dominance, "_MAX_LOOPS", 200)
    result = loop_scores(model, max_points=20)
    assert not result["complete"]
    assert 0 < len(result["loops"]) <= 100
    # The ring of strong links is one loop among millions, and it must be found.
    ring = {f"s{i}" for i in range(n)}
    assert set(result["loops"][0]["nodes"]) == ring


# -- causes --------------------------------------------------------------------------------


def parts(result):
    return {c["id"]: c["contribution"] for c in result["causes"]}


def test_causes_of_a_stock_are_integrals(make):
    """x' = 3 - x / 2 from 0 has the solution x = 6 (1 - exp(-t / 2))."""
    model = make(
        time={"stop": 10, "step": 0.01, "method": "rk4"},
        stocks={"x": {"initial": 0, "inflows": ["into"], "outflows": ["out"]}},
        flows={"into": "3", "out": {"equation": "0.5 * x", "label": "Drain"}},
    )
    result = causes(model, "x", 0, 4)
    assert parts(result)["into"] == pytest.approx(12)
    assert parts(result)["out"] == pytest.approx(6 * (1 - math.exp(-2)) - 12, rel=1e-8)
    assert result["other"] == pytest.approx(0, abs=1e-9)
    drain = next(c for c in result["causes"] if c["id"] == "out")
    assert drain["label"] == "Drain"
    assert drain["after"] == pytest.approx(0.5 * result["after"])
    assert (result["from"], result["to"]) == (0, 4)


def test_causes_of_a_net_flow_are_its_terms(make):
    model = make(
        time={"stop": 5, "step": 0.1, "method": "rk4"},
        constants={"a": 1, "b": 0.02},
        stocks={"x": {"initial": 10, "net_flow": "a * x - b * x ** 2"}},
    )
    result = causes(model, "x", 1, 5)
    assert set(parts(result)) == {"a * x", "b * x ** 2"}
    assert parts(result)["b * x ** 2"] < 0
    assert result["other"] == pytest.approx(0, abs=1e-9)


def test_causes_of_a_product_are_shapley_values(make):
    model = make(
        time={"stop": 10, "step": 1},
        auxiliaries={"x": "2 + time", "y": "3 + 2 * time", "z": "x * y", "w": "exp(-x) * time"},
    )
    result = causes(model, "z", 0, 10)
    # The change of one factor times the mean of the other.
    assert parts(result) == {"x": pytest.approx(10 * 13), "y": pytest.approx(20 * 7)}
    assert result["other"] == pytest.approx(0, abs=1e-9)
    assert set(parts(causes(model, "w", 0, 10))) == {"x", "time"}


def test_causes_with_many_inputs(make):
    names = [f"x{i}" for i in range(12)]
    model = make(
        time={"stop": 10, "step": 1},
        auxiliaries={n: f"{i + 1} * time" for i, n in enumerate(names)}
        | {"total": " + ".join(names)},
    )
    result = causes(model, "total", 0, 10)
    assert parts(result) == {n: pytest.approx(10 * (i + 1)) for i, n in enumerate(names)}


def test_memory_belongs_to_its_only_source(make):
    model = make(
        time={"stop": 20, "step": 0.25},
        auxiliaries={
            "x": "ramp(1, 2, 10)",
            "y": "sin(time)",
            "seen": "smooth(x, 3) + y",
            "mixed": "smooth(x * y, 3)",
            "noisy": "x + random_normal(-9, 9, 0, 1)",
        },
    )
    result = causes(model, "seen", 0, 20)
    assert set(parts(result)) == {"x", "y"}
    assert result["other"] == pytest.approx(0, abs=1e-9)
    mixed = causes(model, "mixed", 0, 15)
    assert parts(mixed) == {}
    assert mixed["other"] == pytest.approx(mixed["after"] - mixed["before"])
    assert parts(causes(model, "noisy", 0, 20)) == {"x": pytest.approx(8)}


@pytest.mark.parametrize(
    "name",
    ["carrying-capacity.yaml", "epidemic.yaml", "regional-migration.yaml", "supply-chain.yaml"],
)
def test_nothing_is_left_over_in_examples(name, examples):
    model = compile_model(load(examples / name))
    span = model.model.time
    for variable in [i for i in model.outputs if model.nodes[i].kind != "data"]:
        result = causes(model, variable, span.start, span.start + (span.stop - span.start) / 2)
        # `other` is a remainder by definition, so the test is that it vanishes.
        scale = max(1, abs(result["before"]), abs(result["after"]))
        assert abs(result["other"]) <= 1e-7 * scale, variable
        change = result["after"] - result["before"]
        assert sum(parts(result).values()) == pytest.approx(change, abs=2e-7 * scale)


def test_causes_of_noise_on_a_stock(make):
    model = make(
        time={"stop": 10, "step": 0.1},
        stocks={"x": {"initial": 1, "net_flow": "2", "noise": "0.5"}},
    )
    result = causes(model, "x", 0, 10)
    assert parts(result) == {"2": pytest.approx(20)}
    assert result["other"] != 0
    assert result["after"] == pytest.approx(run(model).frame["x"].iloc[-1])


def test_causes_errors(examples):
    model = compile_model(load(examples / "regional-migration.yaml"))
    with pytest.raises(ModelError, match="choose an element"):
        causes(model, "population", 0, 10)
    with pytest.raises(ModelError, match="not a variable"):
        causes(model, "nothing", 0, 10)
    for start, stop in ((10, 5), (0, 100), (0, 0.01)):
        with pytest.raises(ModelError):
            causes(model, "total_population", start, stop)
