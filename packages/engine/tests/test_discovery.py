import numpy as np
import pandas as pd
import pytest
from scipy import stats

from stockflow.discovery import find_boxes, importance, run_discovery
from stockflow.errors import Cancelled, ModelError, SimulationError
from stockflow.schema import DiscoverySpec

AREA = {
    "time": {"stop": 1, "step": 1},
    "constants": {"a": 0.5, "b": 0.5, "idle": 0.5, "shift": 0},
    # 1 inside a > 0.6 and b < 0.4, and 0 elsewhere.
    "auxiliaries": {"hit": "if_then_else(a > 0.6 and b < 0.4, 1, 0) + shift", "bad": "ln(a - 0.2)"},
}
UNIT = {"min": 0, "max": 1}


def discover(model, **changes):
    progress = changes.pop("progress", None)
    options = {"overrides": changes.pop("overrides", None), "progress": progress}
    spec = {
        "outcome": {"variable": "hit", "min": 0.5},
        "parameters": {"a": UNIT, "b": UNIT, "idle": UNIT},
        **changes,
    }
    return run_discovery(model, DiscoverySpec.model_validate(spec), **options)


def cube(rows, columns, seed=0):
    x = stats.qmc.LatinHypercube(columns, rng=np.random.default_rng(seed)).random(rows)
    return pd.DataFrame(x, columns=[f"p{i}" for i in range(columns)])


def test_a_known_box_is_found(make):
    result = discover(make(**AREA))
    (box,) = result.boxes
    assert box.limits.keys() == {"a", "b"}  # not the idle one
    assert box.limits["a"].min == pytest.approx(0.6, abs=0.01)
    assert box.limits["b"].max == pytest.approx(0.4, abs=0.02)
    assert box.limits["a"].max is None
    assert box.limits["b"].min is None
    assert max(limit.p_value for limit in box.limits.values()) < 1e-10
    assert box.coverage > 0.97
    assert box.density > 0.95
    assert box.mass == box.runs / 1000
    # Equal parts by symmetry, up to sampling; the parameter without influence gets nothing.
    assert result.importance["a"] == pytest.approx(0.5, abs=0.06)
    assert result.importance["idle"] == 0
    assert sum(result.importance.values()) == pytest.approx(1)
    assert result.path[0] == (1, result.of_interest.mean(), 0)
    assert all(0 <= c <= 1 and 0 <= d <= 1 for c, d, _ in result.path)
    assert result.failed_runs == 0


def test_statistics_of_a_box_agree_with_the_samples(make):
    result = discover(make(**AREA), runs=400)
    box, table = result.boxes[0], result.parameters
    inside = np.ones(len(table), dtype=bool)
    for name, limit in box.limits.items():
        inside &= table[name] >= (-np.inf if limit.min is None else limit.min)
        inside &= table[name] <= (np.inf if limit.max is None else limit.max)
    hits = result.of_interest & inside
    assert box.runs == inside.sum()
    assert box.density == hits.sum() / inside.sum()
    assert box.coverage == hits.sum() / result.of_interest.sum()


def test_several_regions_give_several_boxes():
    table = cube(2000, 3)
    a, b, c = table.to_numpy().T
    boxes, _ = find_boxes(table, ((a > 0.7) & (b < 0.4)) | ((a < 0.2) & (c > 0.5)))
    assert len(boxes) == 2
    first, second = sorted(boxes, key=lambda box: "p1" not in box.limits)
    assert first.limits.keys() == {"p0", "p1"}
    assert first.limits["p0"].min == pytest.approx(0.7, abs=0.02)
    assert second.limits["p0"].max == pytest.approx(0.2, abs=0.02)
    assert second.limits["p2"].min == pytest.approx(0.5, abs=0.03)
    assert min(box.density for box in boxes) > 0.95
    # Coverage counts all cases, so two regions that do not overlap share them.
    assert sum(box.coverage for box in boxes) == pytest.approx(1, abs=0.04)


def test_two_parameters_that_only_matter_together():
    table = cube(1000, 3)
    a, b, _ = table.to_numpy().T
    boxes, _ = find_boxes(table, (a > 0.5) != (b > 0.5))
    assert len(boxes) == 2
    assert all(box.limits.keys() == {"p0", "p1"} and box.density > 0.95 for box in boxes)


def test_chance_makes_no_limits():
    # In noise the search should find nothing; with a real box, nothing about other parameters.
    empty = extra = 0
    for seed in range(20):
        table, rng = cube(500, 4, seed), np.random.default_rng(seed)
        empty += bool(find_boxes(table, rng.random(500) < 0.3)[0])
        real = (table["p0"] > 0.6) & (table["p1"] < 0.4)
        boxes, _ = find_boxes(table, (rng.random(500) < np.where(real, 0.8, 0.1)))
        assert {"p0", "p1"} <= boxes[0].limits.keys()
        extra += bool({"p2", "p3"} & boxes[0].limits.keys())
    assert empty <= 2
    assert extra <= 1


@pytest.mark.parametrize("limit", [-1, 5])
def test_no_cases_or_only_cases(make, limit):
    result = discover(make(**AREA), outcome={"variable": "hit", "min": limit}, runs=200)
    assert result.of_interest.sum() == (200 if limit < 0 else 0)
    assert result.boxes == []
    assert result.path == []
    # The outcome still varies, and what drives it can be said.
    assert result.importance["idle"] == 0
    assert sum(result.importance.values()) == pytest.approx(1)
    flat = discover(make(**AREA), parameters={"idle": UNIT, "shift": UNIT},
                    set={"a": 0}, outcome={"variable": "hit", "min": 9}, runs=200)  # fmt: skip
    assert flat.importance["shift"] == pytest.approx(1)


def test_an_outcome_that_never_varies_has_no_drivers(make):
    result = discover(make(**AREA), parameters={"idle": UNIT, "b": UNIT}, set={"a": 0}, runs=100)
    assert result.importance == {"idle": 0, "b": 0}


def test_failed_runs_are_counted_and_left_out(make):
    # ln(a - 0.2) has no value for a below 0.2: exactly 100 of 500 strata.
    result = discover(make(**AREA), outcome={"variable": "bad", "max": -1}, runs=500)
    assert result.failed_runs == 100
    assert len(result.parameters) == len(result.outcome) == len(result.of_interest) == 400
    assert result.boxes[0].limits["a"].max == pytest.approx(0.2 + np.exp(-1), abs=0.01)
    with pytest.raises(SimulationError, match="every run failed"):
        discover(make(**AREA), outcome={"variable": "bad", "max": 0}, set={"a": 0},
                 parameters={"b": UNIT})  # fmt: skip


def test_fixed_values_go_before_overrides(make):
    model = make(**AREA)
    limits = {"variable": "hit", "min": 0.5}
    options = {"parameters": {"a": UNIT}, "runs": 100, "outcome": limits}
    assert not discover(model, set={"b": 0.9}, overrides={"b": 0.1}, **options).of_interest.any()
    assert discover(model, overrides={"b": 0.1}, **options).of_interest.any()
    shifted = discover(model, overrides={"b": 0.1, "shift": 2}, **options)
    assert shifted.of_interest.all()


def test_mistakes_and_cancelling(make):
    model = make(**AREA)
    with pytest.raises(ModelError, match="'c' is not a constant"):
        discover(model, parameters={"c": UNIT})
    with pytest.raises(ModelError, match="unknown output"):
        discover(model, outcome={"variable": "no", "min": 1})
    long = make(**{**AREA, "time": {"stop": 2_000_000, "step": 1, "save_step": 100_000}})
    with pytest.raises(ModelError, match="too much work"):
        discover(long, runs=20_000)
    seen = []
    discover(model, progress=seen.append)
    assert seen == sorted(seen)
    assert seen[-1] == 1

    def stop(fraction):
        raise Cancelled

    with pytest.raises(Cancelled):
        discover(model, progress=stop)


def test_every_run_has_noise_of_its_own(make):
    model = make(
        time={"stop": 1, "step": 0.5},
        constants={"level": 0},
        stocks={"x": {"initial": "level", "noise": "1"}},
    )
    result = discover(
        model, outcome={"variable": "x", "min": 0}, parameters={"level": {"min": 0, "max": 1e-9}}
    )
    assert result.outcome.std() == pytest.approx(1, rel=0.1)


def test_processes_can_be_explored(make):
    model = make(
        time={"stop": 5, "step": 1},
        constants={"rate": 5, "idle": 1},
        processes={"desk": {"arrivals": "rate", "stages": [{"name": "talk", "duration": 0.1}]}},
    )
    result = discover(
        model, outcome={"variable": "desk_arrived", "min": 50}, runs=150,
        parameters={"rate": {"min": 1, "max": 20}, "idle": UNIT},
    )  # fmt: skip
    assert result.boxes[0].limits["rate"].min == pytest.approx(10, abs=1.5)
    assert result.importance["rate"] > 0.95


# -- importance ----------------------------------------------------------------------------


def test_importance_of_a_sum_is_the_share_of_the_variance():
    x = cube(1000, 3).to_numpy()
    assert importance(x, x[:, 0] + 2 * x[:, 1]) == pytest.approx([0.2, 0.8, 0], abs=1e-5)


def test_importance_matches_exact_shapley_effects():
    # Ishigami function: variance parts are known; the interaction of 1 and 3 is halved.
    u = cube(4000, 3, 2).to_numpy() * 2 * np.pi - np.pi
    y = np.sin(u[:, 0]) + 7 * np.sin(u[:, 1]) ** 2 + 0.1 * u[:, 2] ** 4 * np.sin(u[:, 0])
    alone, second = 0.5 * (1 + 0.1 * np.pi**4 / 5) ** 2, 49 / 8
    both = 0.01 * np.pi**8 * 8 / 225
    exact = np.array([alone + both / 2, second, both / 2]) / (alone + second + both)
    assert importance(u, y) == pytest.approx(exact, abs=0.02)


def test_importance_of_a_pure_interaction_is_shared():
    x = cube(1000, 4).to_numpy()
    shares = importance(x, ((x[:, 0] > 0.5) != (x[:, 1] > 0.5)).astype(float))
    assert shares == pytest.approx([0.5, 0.5, 0, 0], abs=0.03)
    assert importance(x[:, :1], x[:, 0]).tolist() == [1]
    assert importance(x, np.ones(1000)).tolist() == [0, 0, 0, 0]
