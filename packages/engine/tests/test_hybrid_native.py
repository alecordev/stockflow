"""Agents and processes as machine code: the numbers of the Python version, and theory."""

import math
import threading
from pathlib import Path

import numpy as np
import pytest

from stockflow import simulate
from stockflow.compiler import compile_model
from stockflow.errors import Cancelled, SimulationError
from stockflow.expressions import parse
from stockflow.hybrid_kernels import pairwise_sum
from stockflow.hybrid_native import GroupCode, NotCompilable, _check
from stockflow.loader import load
from stockflow.simulate import run, run_batch


@pytest.fixture(autouse=True)
def loaded():
    simulate.warm_up()


@pytest.fixture
def compare(monkeypatch):
    """Run in Python and as machine code; both frames must be the same."""

    def both(model, exact=True, **options):
        frames = []
        for native in (False, True):
            monkeypatch.setattr(simulate, "_compile_pays", lambda *_, native=native: native)
            if native:  # no silent repetition in Python
                monkeypatch.setattr(simulate, "_integrate", None)
            frames.append(run(model, include_hidden=True, **options).frame)
            monkeypatch.undo()
        expected, found = frames
        if exact:
            assert (expected.to_numpy() == found.to_numpy()).all()
        else:
            np.testing.assert_allclose(found, expected, rtol=1e-12, atol=1e-12)
        return found

    return both


def population(**more):
    return {"count": 300, **more}


STATES = {
    "states": ["a", "b", "c"],
    "initial_state": {"a": 0.5, "b": 0.3, "c": 0.2},
    "transitions": [
        {"from": "a", "to": "b", "rate": "0.1 + 0.1 * in_a", "set": {"x": "x + index"}},
        {"from": "a", "to": "c", "rate": "0.2 * x / 100"},
        {"from": "a", "to": "a", "after": "random_uniform(1, 9)"},
        {"from": "b", "to": "c", "after": "random_exponential(3)", "set": {"y": "index % 3"}},
        {"from": "b", "to": "a", "when": "time_in_state >= 1.5 and x > 50"},
        {"from": "c", "to": "a", "when": "random_uniform(0, 1) < 0.1"},
        {"from": "c", "to": "b", "when": "y > 1"},
    ],
    "attributes": {
        "x": {"initial": "random_uniform(0, 100)", "rate": "1 - x / 50 + in_b"},
        "y": {"initial": "in_c + x / 1000", "next": "y + random_normal(-1, 1, 0, 0.1)"},
        "z": "x + y",
    },
}  # fmt: skip
GROUPS = {
    "states": population(**STATES),
    "open": population(**STATES, arrivals=60, departures="0.05 + in_b / 10"),
    "open_shares": population(
        states=["a", "b", "c"],
        initial_state={"a": "random_uniform(0.2, 0.2)", "b": 0.3, "c": 0.5},
        attributes={"n": "index", "since": "time + time_in_state"},
        arrivals="random_uniform(0, 100)",
        departures=0.1,
    ),
    "no_states": population(attributes={"x": {"rate": "time_in_state"}}, arrivals=20, departures=3),
    "empty": {"count": 0, "arrivals": 0.5, "departures": 1, "attributes": {"x": "index"}},
    "leaving": population(departures="50 * (index < 200)", attributes={"i": "index"}),
    **{
        kind: population(
            states=["s", "i", "r"],
            initial_state={"s": "index >= 5", "i": "index < 5", "r": 0},
            transitions=[
                {"from": "s", "to": "i", "rate": "0.3 * neighbors_i / neighbors"},
                {"from": "i", "to": "r", "after": 4},
                {"from": "r", "to": "s", "rate": "0.05 * (neighbors_r < 3)"},
            ],
            attributes={"near": {"next": "neighbors_i + 10 * neighbors_r"}},
            network={"kind": kind, "degree": 6, "rewiring": 0.2},
        )
        for kind in ("random", "small_world", "scale_free")
    },
}


@pytest.mark.parametrize("name", GROUPS)
@pytest.mark.parametrize("step", [1, 0.1])
def test_populations_give_the_same_numbers(make, compare, name, step):
    model = make(time={"start": 2, "stop": 22, "step": step}, agents={"g": GROUPS[name]})
    found = compare(model)
    if name == "leaving":  # 200 of 300 at a high rate, the others never
        assert found.g_total_i.iloc[-1] == sum(range(200, 300))


def desk(name="desk", **more):
    return {"name": name, "resource": "clerk", "duration": "random_exponential(1)", **more}


PROCESSES = {
    "one": {"arrivals": 0.6, "resources": {"clerk": 1}, "stages": [desk()]},
    "impatient": {
        "arrivals": 9,
        "resources": {"clerk": 2},
        "stages": [desk(patience="random_uniform(0, 3)", next={"exit": 2, "desk": 1})],
    },
    "shared": {
        "arrivals": "2 + sin(time)",
        "initial": 100,
        "resources": {"clerk": "2 + 3 * (time > 5)", "bed": "random_uniform(3, 9)"},
        "stages": [
            desk("a", patience=9, next={"b": "random_uniform(0, 1)", "c": 0.5, "exit": 0}),
            desk("b", units=2, duration=0.5),
            desk("c", resource="bed", duration="random_uniform(0, time)", patience=2),
            {"name": "d", "duration": 0, "next": {"exit": 1}},
        ],
    },
    "instant": {"arrivals": 50, "stages": [{"name": "s", "duration": 0}]},
}


@pytest.mark.parametrize("name", PROCESSES)
@pytest.mark.parametrize("step", [5, 0.25])
def test_processes_give_the_same_numbers(make, compare, name, step):
    model = make(time={"stop": 200, "step": step}, processes={"g": PROCESSES[name]})
    found = compare(model)
    inside = found.filter(regex="_(queue|busy)$").sum(axis=1)
    assert (inside == found.g_in_system).all()
    assert (found.g_arrived == found.g_completed + found.g_abandoned + found.g_in_system).all()


@pytest.mark.parametrize("method", ["euler", "heun", "rk4", "rk45", "stiff"])
def test_groups_stocks_delays_and_noise_together(make, compare, method):
    model = make(
        time={"stop": 30, "step": 0.5, "save_step": 1, "method": method},
        constants={"k": 0.1},
        agents={"g": {**GROUPS["open"], "arrivals": "10 + s / 10 + k"}, "h": GROUPS["small_world"]},
        processes={
            "p": {**PROCESSES["impatient"], "arrivals": "late / 100", "resources": {"clerk": "s"}}
        },
        stocks={
            "s": {
                "initial": "g.a + p.in_system",
                "inflows": ["up"],
                "outflows": ["down"],
                "non_negative": True,
            },
            "w": {"initial": 1, "net_flow": "-0.1 * w", "noise": "0.2 * w"},
        },
        flows={"up": "g.b * k", "down": "40 * step(1, 9.5)"},
        auxiliaries={
            "late": "delay_fixed(g.count, 2 + k * 10, 7)",
            "held": "sample_if_true(h.i > 20, h.i, w) + random_uniform(0, 1)",
            "fixed": "k * 3",
        },
    )
    compare(model, exact=method in ("euler", "heun", "rk4"))


@pytest.mark.parametrize("name", ["contagion-network", "clinic"])
def test_a_batch_is_a_series_of_single_runs(examples: Path, monkeypatch, name):
    model = compile_model(load(examples / f"{name}.yaml"))
    outputs = model.outputs
    key = next(iter(model.model.scenarios.values())).set.keys()
    samples = {k: model.constants[k] * np.array([0.8, 1, 1, 1.2, 0.9]) for k in key}
    _, table = run_batch(model, samples, outputs, seed=11)
    monkeypatch.setattr(simulate, "_THREADS", 1)
    _, alone = run_batch(model, samples, outputs, seed=11)
    np.testing.assert_array_equal(table, alone)
    _, first = run_batch(model, {k: v[:2] for k, v in samples.items()}, outputs, seed=11)
    np.testing.assert_array_equal(table[:, :, :2], first)
    monkeypatch.setattr(simulate, "_compile_pays", lambda *_: False)
    for i in (0, 2, 4):
        chosen = {k: v[i] for k, v in samples.items()}
        frame = run(model, chosen, seed=11 + i).frame
        np.testing.assert_array_equal(table[:, :, i], frame.to_numpy())
    # Runs 0 and 2 now meet the same random numbers.
    same = {k: v[[1, 2, 1, 2]] for k, v in samples.items()}
    _, pairs = run_batch(model, same, outputs, seed=11, futures=2)
    np.testing.assert_array_equal(pairs[:, :, :2], pairs[:, :, 2:])
    np.testing.assert_array_equal(pairs[:, :, 1], table[:, :, 1])
    assert (pairs[:, :, 0] != pairs[:, :, 1]).any()


def test_shared_futures_are_those_of_separate_batches(make):
    model = make(
        time={"stop": 9}, constants={"k": 1}, auxiliaries={"y": "k * random_normal(-9, 9, 0, 1)"}
    )
    k = np.arange(1.0, 8)
    _, table = run_batch(model, {"k": k}, ["y"], seed=3, futures=3)
    parts = [run_batch(model, {"k": k[i : i + 3]}, ["y"], seed=3)[1] for i in (0, 3)]
    np.testing.assert_array_equal(table[..., :6], np.concatenate(parts, axis=2))


def test_waits_agree_with_erlang_c(make):
    # Three clerks, load 2.1: P(wait) = C, mean wait = C / (3 - 2.1).
    group = {"arrivals": 2.1, "resources": {"clerk": 3}, "stages": [desk()]}
    model = make(time={"stop": 5000, "step": 5}, constants={"k": 1}, processes={"g": group})
    _, table = run_batch(model, {"k": np.ones(40)}, ["g_desk_wait", "g_mean_duration"])
    terms = [2.1**i / math.factorial(i) for i in range(3)]
    last = 2.1**3 / 6 * 3 / 0.9
    wait = last / (sum(terms) + last) / 0.9
    waits = table[-1, 0]
    assert waits.mean() == pytest.approx(wait, abs=4 * waits.std(ddof=1) / math.sqrt(40))
    assert waits.std(ddof=1) < 0.1 * wait
    assert table[-1, 1].mean() == pytest.approx(wait + 1, abs=0.02)


def test_states_decay_exponentially(make):
    group = {"count": 2000, "states": ["a", "b"]}
    group["transitions"] = [{"from": "a", "to": "b", "rate": "k"}]
    model = make(time={"stop": 10, "step": 0.5}, constants={"k": 0.2}, agents={"g": group})
    times, table = run_batch(model, {"k": np.full(200, 0.2)}, ["g_a", "g_b"])
    share = np.exp(-0.2 * times)
    error = np.sqrt(share * (1 - share) / 400_000)
    assert np.all(np.abs(table[:, 0].mean(axis=1) / 2000 - share) <= 4.5 * error + 1e-12)
    assert np.all(table.sum(axis=1) == 2000)


def test_growing_populations_and_queues(make, compare):
    """Arrays grow during the run; without random numbers the result is known."""
    group = {"count": 1, "arrivals": 400, "attributes": {"i": "index"}, "max_count": 100_000}
    found = compare(make(time={"stop": 50}, agents={"g": group}))
    n = found.g_count
    assert n.iloc[-1] > 15_000
    np.testing.assert_array_equal(found.g_total_i, n * (n - 1) / 2)
    line = {"arrivals": 100, "resources": {"clerk": 1}, "stages": [desk(duration=1, patience=20)]}
    found = compare(make(time={"stop": 60}, processes={"g": line}))
    assert found.g_completed.iloc[-1] == 59
    assert found.g_in_system.iloc[-1] == pytest.approx(2000, rel=0.1)


@pytest.mark.parametrize(
    ("section", "group", "message"),
    [
        ("agents", {"arrivals": 90, "max_count": 200}, r"max_count \(200\)"),
        ("agents", {"arrivals": 1e5, "max_count": 200}, r"max_count \(200\)"),
        ("agents", {"arrivals": "5 - time"}, r"agents\.g\.arrivals"),
        ("agents", {"departures": "5 - time"}, r"agents\.g\.departures"),
        ("agents", {"attributes": {"x": {"rate": "1 / (time - 2)"}}}, r"attributes\.x\.rate .* 2"),
        ("agents", {**STATES, "attributes": {"x": 1, "y": {"next": "ln(3 - time)"}}}, "y.next"),
        ("processes", {**PROCESSES["one"], "arrivals": 99, "max_in_system": 50}, "max_in_system"),
        ("processes", {**PROCESSES["one"], "stages": [desk(duration="3 - time")]}, "duration"),
        ("processes", {**PROCESSES["one"], "stages": [desk(next={"exit": "time < 3"})]}, "shares"),
        ("processes", {**PROCESSES["one"], "resources": {"clerk": "2 - time"}}, "clerk"),
        (
            "processes",
            {**PROCESSES["one"], "stages": [desk(duration=0, next={"desk": 1})]},
            "without duration",
        ),
    ],
)
def test_impossible_numbers_are_explained_and_marked(make, monkeypatch, section, group, message):
    monkeypatch.setattr(simulate, "_compile_pays", lambda *_: True)
    model = make(time={"stop": 10}, constants={"k": 1}, **{section: {"g": group}})
    with pytest.raises(SimulationError, match=message):
        run(model)
    _, table = run_batch(model, {"k": np.ones(2)}, model.outputs)
    assert np.isnan(table).all()


def test_failed_runs_of_a_batch_do_not_touch_the_others(make):
    model = make(
        time={"stop": 10},
        constants={"k": 1},
        processes={"g": PROCESSES["one"]},
        auxiliaries={"bad": "1 / (k - 2)", "late": "1 / (time - k)"},
    )
    _, table = run_batch(model, {"k": np.array([0.5, 2, 3, 0.7])}, ["g_arrived", "bad"])
    assert np.isnan(table).any(axis=(0, 1)).tolist() == [False, True, True, False]
    assert table[0, 1, 0] == 1 / -1.5


def test_what_cannot_be_compiled_runs_in_python(make):
    twice = {"count": 5, "attributes": {"x": {"next": "0 < random_uniform(0, 1) < 1"}}}
    model = make(time={"stop": 5}, constants={"k": 1}, agents={"g": twice})
    assert model.native.groups is None
    _, table = run_batch(model, {"k": np.ones(3)}, ["g_mean_x"])
    assert np.all(table[1:] == 1)
    many = make(
        time={"stop": 5}, constants={"k": 1}, processes=dict.fromkeys("abcdefghi", PROCESSES["one"])
    )
    assert many.native.groups is None
    assert run_batch(many, {"k": np.ones(1)}, ["i_arrived"])[1][-1] >= 0


@pytest.mark.parametrize("text", ["1 / 0", "x + 1 % (2 - 2)", "0 < random_exponential(1) < 2"])
def test_check_refuses_what_python_computes_differently(text):
    with pytest.raises(NotCompilable):
        _check(parse(text))
    _check(parse("1 / 2 + x / 0.5 + (0 < random_exponential(1)) + -pi % 3"))


def test_names_of_agents_hide_those_of_the_model_only_for_agents(make, compare):
    group = {
        "count": 2,
        "states": ["u", "v"],
        "initial_state": {"u": "x", "v": "1 - x"},  # the constant: attributes are not known yet
        "attributes": {"x": {"initial": 7, "next": "x + y"}, "y": "k"},
        "arrivals": 30,
    }
    constants = {"x": 1, "y": 100, "k": 3}
    found = compare(make(time={"stop": 4}, constants=constants, agents={"g": group}))
    assert (found.g_u == found.g_count).all()
    assert found.g_total_y.iloc[-1] == 3 * found.g_count.iloc[-1]


def test_group_code_lists_what_groups_read(make):
    model = make(constants={"k": 1, "n": 5}, agents={"g": {"count": "n", "departures": "k"}})
    code = GroupCode(model.groups)
    assert code.reads == ["k"]
    assert len(code.formulas) == 1
    assert [a.dtype for a in code.arrays()] == [np.int64] * 4


@pytest.mark.parametrize("size", [0, 1, 7, 8, 127, 128, 129, 1000, 4097])
def test_sums_are_rounded_like_those_of_numpy(size):
    values = np.random.default_rng(size).normal(size=size + 3) * 10.0 ** np.arange(size + 3).clip(
        0, 9
    )
    assert pairwise_sum(values, size) == values[:size].sum()


def test_progress_and_cancelling(make):
    model = make(
        time={"stop": 1e5, "save_step": 1000}, constants={"k": 1}, agents={"g": GROUPS["states"]}
    )
    seen = []

    def stop(fraction):
        seen.append(fraction)
        if len(seen) > 2:
            raise Cancelled

    before = threading.active_count()
    with pytest.raises(Cancelled):
        run_batch(model, {"k": np.ones(50)}, ["g_a"], progress=stop)
    assert threading.active_count() == before
    assert 0 < seen[-1] < 1
    assert seen == sorted(seen)
    reports = []
    run_batch(make(time={"stop": 5}, constants={"k": 1}, agents={"g": GROUPS["states"]}),
              {"k": np.ones(9)}, ["g_a"], progress=reports.append)  # fmt: skip
    assert reports[-1] == 1
