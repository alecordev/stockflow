"""Agents and processes, compared with theory."""

import math
from collections.abc import Callable, Mapping
from typing import Any

import numpy as np
import pytest

from stockflow.errors import Issue, SimulationError
from stockflow.hybrid import GroupPlan, _links, plan_groups
from stockflow.loader import build_model
from stockflow.schema import Network

Value = float | Callable[[float], float]


def plan(section: str, group: Mapping[str, Any], **model: Any) -> tuple[list[GroupPlan], list[Any]]:
    document = build_model({"name": "test", section: {"g": group}, **model})
    dims = {
        name: item.dims
        for part in (document.constants, document.stocks, document.auxiliaries)
        for name, item in part.items()
    }
    plans, issues = plan_groups(document, dims)
    if not issues:
        expected = list(document.hybrid_outputs())
        assert [o for p in plans for o in p.outputs] == expected
    return plans, issues


def simulate(
    section: str,
    group: Mapping[str, Any],
    stop: float,
    dt: float = 1.0,
    seed: int = 1,
    values: Mapping[str, Value] | None = None,
    **model: Any,
) -> dict[str, np.ndarray]:
    """Run one group with given values of the quantities around it."""
    plans, issues = plan(section, group, **model)
    assert issues == []
    (chosen,) = plans

    def at(ids: tuple[str, ...], t: float) -> list[float]:
        found = [(values or {})[i] for i in ids]
        return [v(t) if callable(v) else v for v in found]

    simulator = chosen.create(0.0, stop, dt)
    rows = [simulator.start(at(chosen.start_reads, 0.0), np.random.default_rng(seed))]
    for n in range(round(stop / dt)):
        rows.append(simulator.step(at(chosen.reads, n * dt), n * dt))
    table = np.array(rows)
    return {o.removeprefix("g_"): table[:, i] for i, o in enumerate(chosen.outputs)}


def agents(group: Mapping[str, Any], stop: float, **more: Any) -> dict[str, np.ndarray]:
    return simulate("agents", group, stop, **more)


def process(group: Mapping[str, Any], stop: float, **more: Any) -> dict[str, np.ndarray]:
    return simulate("processes", group, stop, **more)


# -- agents --------------------------------------------------------------------------------


def two_states(**transition: Any) -> dict[str, Any]:
    return {"states": ["a", "b"], "transitions": [{"from": "a", "to": "b", **transition}]}


def test_constant_rate_gives_exponential_decay() -> None:
    n = 40_000
    out = agents({"count": n, **two_states(rate="k")}, 20, values={"k": 0.1}, constants={"k": 0.1})
    share = np.exp(-0.1 * np.arange(21))
    # Five standard deviations of a binomial number.
    assert np.all(np.abs(out["a"] - n * share) <= 5 * np.sqrt(n * share * (1 - share)) + 1e-9)
    assert np.all(out["a"] + out["b"] == n)
    assert out["a_to_b"][0] == 0
    np.testing.assert_allclose(out["a_to_b"][1:], -np.diff(out["a"]))


def test_flow_is_per_unit_of_time() -> None:
    out = agents({"count": 1000, **two_states(rate=1)}, 2, dt=0.25)
    np.testing.assert_allclose(out["a_to_b"][1:] * 0.25, -np.diff(out["a"]))


def test_competing_rates_share_in_proportion() -> None:
    n = 40_000
    group = {
        "count": n,
        "states": ["a", "b", "c"],
        "transitions": [
            {"from": "a", "to": "b", "rate": 0.3},
            {"from": "a", "to": "c", "rate": 0.1},
        ],
    }
    out = agents(group, 100)
    assert out["a"][-1] == 0
    assert out["b"][-1] / n == pytest.approx(0.75, abs=5 * math.sqrt(0.75 * 0.25 / n))
    left = n * math.exp(-0.4)
    assert out["a"][1] == pytest.approx(left, abs=5 * math.sqrt(left))


@pytest.mark.parametrize("dt", [1.0, 0.1, 0.25])
def test_after_is_exact_and_chains_do_not_drift(dt: float) -> None:
    group = {
        "count": 3,
        "states": ["a", "b", "c", "d"],
        "transitions": [
            {"from": "a", "to": "b", "after": 3},
            {"from": "b", "to": "c", "after": 2.5},
            {"from": "c", "to": "d", "after": 2.5},
        ],
    }
    out = agents(group, 10, dt=dt)
    times = np.arange(len(out["a"])) * dt
    assert times[np.argmax(out["b"] > 0)] == pytest.approx(3)
    assert times[np.argmax(out["c"] > 0)] == pytest.approx(math.ceil(round(5.5 / dt, 9)) * dt)
    assert times[np.argmax(out["d"] > 0)] == pytest.approx(8)


def test_after_with_exponential_time_decays_like_a_rate() -> None:
    n = 40_000
    out = agents({"count": n, **two_states(after="random_exponential(8)")}, 24)
    share = np.exp(-np.arange(25) / 8)
    assert np.all(np.abs(out["a"] - n * share) <= 5 * np.sqrt(n * share * (1 - share)) + 1e-9)


def test_when_acts_in_the_step_that_starts_with_the_condition() -> None:
    out = agents({"count": 5, **two_states(when="time_in_state >= 0.3")}, 1, dt=0.1)
    assert out["a"][:4].tolist() == [5, 5, 5, 5]
    assert out["b"][4] == 5
    first_wins = {
        "count": 5,
        "states": ["a", "b", "c"],
        "transitions": [
            {"from": "a", "to": "c", "rate": "step(1e9, 2)"},
            {"from": "a", "to": "b", "when": "time >= 2"},
            {"from": "a", "to": "c", "when": "time >= 2"},
        ],
    }
    out = agents(first_wins, 3)
    assert (out["a"][2], out["b"][3], out["c"][3]) == (5, 5, 0)


def test_attributes_and_set() -> None:
    group = {
        "count": 4,
        "attributes": {
            "double": "2 * index",
            "sum_of_both": "double + index",
            "age": {"initial": 10, "rate": 0.5},
            "level": {"initial": 1, "next": "level * 2"},
        },
        **two_states(when="time >= 2", set={"age": "level", "double": "age + 100"}),
    }
    out = agents(group, 3)
    assert out["total_double"][0] == 2 * (0 + 1 + 2 + 3)
    assert out["mean_sum_of_both"][0] == 3 * 1.5
    assert out["mean_age"].tolist() == [10, 10.5, 11, 4]  # `level` at time 2, no ageing
    assert out["mean_level"].tolist() == [1, 2, 4, 8]
    assert out["mean_double"][3] == 111


def test_initial_shares_are_exact_and_may_differ_between_agents() -> None:
    shares = {"a": 0.99, "b": 0.01}
    out = agents({"count": 1000, "states": ["a", "b"], "initial_state": shares}, 1)
    assert (out["a"][0], out["b"][0]) == (990, 10)
    chosen = {"a": "index >= 3", "b": "index < 3"}
    out = agents({"count": 1000, "states": ["a", "b"], "initial_state": chosen}, 1)
    assert out["b"][0] == 3
    with pytest.raises(SimulationError, match=r"initial_state: the shares add up to 0\.01"):
        agents({"states": ["a", "b"], "initial_state": {"b": 0.01}}, 1)


def test_births_and_deaths_reach_a_poisson_number() -> None:
    # Arrivals at rate L and departures at rate d: the number is Poisson with mean L / d,
    # also when the step is not short, because agents may leave in the step of their arrival.
    group = {"count": 400, "arrivals": 200, "departures": 0.5}
    out = agents(group, 4000)["count"][20:]
    correlation = math.exp(-0.5)
    error = math.sqrt(400 / len(out) * (1 + correlation) / (1 - correlation))
    assert out.mean() == pytest.approx(400, abs=5 * error)
    assert out.var() == pytest.approx(400, rel=0.15)


def test_arrivals_keep_states_attributes_and_new_indices() -> None:
    group = {
        "count": 10,
        "arrivals": 500,
        "states": ["a", "b"],
        "initial_state": {"a": 0.8, "b": 0.2},
        "attributes": {"number": "index", "entry": "time"},
    }
    out = agents(group, 40)
    count = out["count"][-1]
    assert count == pytest.approx(20_010, abs=5 * math.sqrt(20_000))
    assert np.all(out["a"] + out["b"] == out["count"])
    assert out["b"][-1] / count == pytest.approx(0.2, abs=5 * math.sqrt(0.16 / count))
    assert out["total_number"][-1] == count * (count - 1) / 2  # 0, 1, 2, ... without gaps
    assert out["mean_entry"][-1] == pytest.approx(19.5, abs=0.5)


def test_population_can_die_out() -> None:
    out = agents({"count": 5, "departures": 50, "attributes": {"x": 3}}, 2)
    assert (out["count"][-1], out["mean_x"][-1], out["total_x"][-1]) == (0, 0, 0)


@pytest.mark.parametrize("kind", ["random", "small_world", "scale_free"])
@pytest.mark.parametrize(
    ("n", "degree"),
    [(1000, 6), (1001, 7), (50, 1), (7, 6), (6, 5), (12, 9), (4, 9), (1, 3), (300, 200)],
)
def test_networks_have_the_mean_degree_and_no_double_links(kind: Any, n: int, degree: int) -> None:
    for rewiring in (0.0, 0.3, 1.0) if kind == "small_world" else (0.0,):
        network = Network(kind=kind, degree=degree, rewiring=rewiring)
        a, b = _links(network, n, np.random.default_rng(3))
        assert len(a) == min(math.floor(n * degree / 2 + 0.5), n * (n - 1) // 2)
        assert np.all(a != b)
        assert np.all((a >= 0) & (a < n) & (b >= 0) & (b < n))
        assert len({frozenset(p) for p in zip(a.tolist(), b.tolist(), strict=True)}) == len(a)


def test_networks_have_their_shape() -> None:
    n = 20_000
    rng = np.random.default_rng(5)

    def degrees(**spec: Any) -> np.ndarray:
        return np.bincount(np.concatenate(_links(Network(**spec), n, rng)), minlength=n)

    random = degrees(kind="random", degree=6)
    assert random.var() == pytest.approx(6, rel=0.05)  # Poisson
    ring = degrees(kind="small_world", degree=6, rewiring=0)
    assert np.all(ring == 6)
    # Barabasi-Albert with m links per agent: P(k) = 2 m (m + 1) / (k (k + 1) (k + 2)).
    free = degrees(kind="scale_free", degree=6)
    for k in (3, 4, 6):
        assert (free == k).mean() == pytest.approx(24 / (k * (k + 1) * (k + 2)), rel=0.06)
    assert (free >= 30).mean() == pytest.approx(12 / (30 * 31), rel=0.25)


def test_neighbors_are_counted() -> None:
    group = {
        "count": 100,
        "states": ["well", "ill"],
        "initial_state": {"well": "index != 50", "ill": "index == 50"},
        "attributes": {"n": "neighbors", "ill_around": {"next": "neighbors_ill"}},
        "transitions": [{"from": "well", "to": "ill", "when": "neighbors_ill > 0"}],
        "network": {"kind": "small_world", "degree": 4, "rewiring": 0},
    }
    out = agents(group, 5)
    assert out["mean_n"][0] == 4
    # On a ring with two neighbours on each side the front advances by two on both sides.
    assert out["ill"].tolist() == [1, 5, 9, 13, 17, 21]
    assert out["total_ill_around"][1] == 4


def test_epidemic_final_size() -> None:
    # Everybody meets everybody: the share z that escapes solves z = exp(-r0 (1 - z)).
    n = 50_000
    group = {
        "count": n,
        "states": ["s", "i", "r"],
        "initial_state": {"s": 0.99, "i": 0.01, "r": 0},
        "transitions": [
            {"from": "s", "to": "i", "rate": "beta * ill / 50000"},
            {"from": "i", "to": "r", "after": 5},
        ],
    }
    plans, issues = plan("agents", group, constants={"beta": 0.4, "ill": 0})
    assert not issues
    simulator = plans[0].create(0, 100, 0.25)
    row = simulator.start([], np.random.default_rng(2))
    assert set(plans[0].reads) == {"beta", "ill"}
    for step in range(400):
        given = {"beta": 0.4, "ill": row[2]}
        row = simulator.step([given[i] for i in plans[0].reads], step * 0.25)
    z = 0.5
    for _ in range(200):
        z = 0.99 * math.exp(-2 * (1 - z))
    assert row[2] == 0
    assert row[1] / n == pytest.approx(z, abs=0.012)


def test_arrays_lookups_and_random_functions_in_agents() -> None:
    group = {
        "count": 20_000,
        "attributes": {
            "u": "random_uniform(2, 4)",
            "n": "random_normal(-100, 100, 5, 2)",
            "e": "random_exponential(3)",
            "sum_of": "sum(pop[:]) + pop[south] + table(0.5)",
            "safe": "0 if none == 0 else 1 / none",
        },
    }
    out = agents(
        group,
        1,
        values={"pop[north]": 1.0, "pop[south]": 10.0, "none": 0.0},
        dimensions={"region": ["north", "south"]},
        constants={"pop": {"dims": ["region"], "value": [1, 10]}, "none": 0},
        lookups={"table": [[0, 0], [1, 100]]},
    )
    assert out["mean_u"][0] == pytest.approx(3, abs=0.03)
    assert out["mean_n"][0] == pytest.approx(5, abs=0.08)
    assert out["mean_e"][0] == pytest.approx(3, abs=0.12)
    assert out["mean_sum_of"][0] == 71
    assert out["mean_safe"][0] == 0


# -- processes -----------------------------------------------------------------------------


def erlang_c(servers: int, load: float) -> float:
    """Probability of waiting with ``load`` = arrival rate * mean service time."""
    terms = [load**k / math.factorial(k) for k in range(servers)]
    last = load**servers / math.factorial(servers) * servers / (servers - load)
    return last / (sum(terms) + last)


def station(**stage: Any) -> dict[str, Any]:
    return {"name": "desk", "resource": "clerk", "duration": "random_exponential(1)", **stage}


@pytest.mark.parametrize(("servers", "rate", "tolerance"), [(1, 0.6, 0.12), (3, 2.1, 0.06)])
def test_mean_wait_is_that_of_erlang_c(servers: int, rate: float, tolerance: float) -> None:
    # The tolerance is about four standard errors of the mean of 100,000 correlated waits.
    stop = 100_000 / rate
    group = {"arrivals": rate, "resources": {"clerk": servers}, "stages": [station()]}
    out = process(group, stop, dt=stop / 20_000)
    wait = erlang_c(servers, rate) / (servers - rate)
    assert out["desk_wait"][-1] == pytest.approx(wait, abs=tolerance)
    assert out["mean_duration"][-1] == pytest.approx(wait + 1, abs=tolerance)
    # Little's law for the queue, the servers and the system; numbers seen at the steps.
    assert out["desk_queue"].mean() == pytest.approx(rate * wait, rel=0.1)
    assert out["desk_busy"].mean() == pytest.approx(rate, rel=0.03)
    assert out["clerk_use"].mean() == pytest.approx(rate / servers, rel=0.03)
    assert out["in_system"].mean() == pytest.approx(rate * out["mean_duration"][-1], rel=0.05)


def test_result_does_not_depend_on_the_step() -> None:
    # Deterministic service (M/D/1): the mean wait is half of that of M/M/1.
    group = {"arrivals": 0.6, "resources": {"clerk": 1}, "stages": [station(duration=1)]}
    for dt in (2, 50):
        out = process(group, 100_000, dt=dt)
        assert out["desk_wait"][-1] == pytest.approx(0.75, abs=0.05)


def test_infinite_servers_hold_a_poisson_number() -> None:
    out = process({"arrivals": 20, "stages": [{"name": "stay", "duration": 3}]}, 20_000, dt=5)
    number = out["stay_busy"][2:]  # independent, as steps are longer than a stay
    assert number.mean() == pytest.approx(60, abs=5 * math.sqrt(60 / len(number)))
    assert number.var() == pytest.approx(60, rel=0.15)


def test_abandonment_agrees_with_erlang_a() -> None:
    # One server and exponential patience: birth-death chain with deaths 1 + (k - 1) / 2.
    group = {
        "arrivals": 1.5,
        "resources": {"clerk": 1},
        "stages": [station(patience="random_exponential(2)")],
    }
    out = process(group, 60_000, dt=5)
    weights = [1.0]
    for k in range(1, 80):
        weights.append(weights[-1] * 1.5 / (1 + (k - 1) / 2))
    chance = np.array(weights) / sum(weights)
    queue = sum((k - 1) * p for k, p in enumerate(chance) if k > 1)
    assert out["abandoned"][-1] / out["arrived"][-1] == pytest.approx(queue / 2 / 1.5, abs=0.012)
    assert out["desk_wait"][-1] == pytest.approx(queue / 1.5, abs=0.03)
    np.testing.assert_array_equal(
        out["arrived"], out["completed"] + out["abandoned"] + out["in_system"]
    )
    np.testing.assert_array_equal(out["in_system"], out["desk_queue"] + out["desk_busy"])


def test_routing_shares_are_scaled() -> None:
    # From `visit` 1 of 4 goes to `lab` and comes back: visits per customer are 4 / 3.
    group = {
        "arrivals": 50,
        "stages": [
            {"name": "visit", "duration": 0.1, "next": {"exit": 6, "lab": 2}},
            {"name": "lab", "duration": 0.5, "next": {"visit": 1}},
        ],
    }
    out = process(group, 1000)
    assert out["mean_duration"][-1] == pytest.approx(4 / 3 * 0.1 + 1 / 3 * 0.5, abs=0.01)


def test_initial_customers_and_changing_resources() -> None:
    group = {
        "arrivals": 0,
        "initial": 6,
        "resources": {"clerk": "clerks"},
        "stages": [station(duration=2.5)],
    }
    clerks = {"clerks": lambda t: 2.9 if t < 2 else 0.0 if t < 5 else 4.0}
    out = process(group, 9, values=clerks, constants={"clerks": 0})
    assert out["desk_queue"].tolist() == [6, 4, 4, 4, 4, 4, 0, 0, 0, 0]
    assert out["desk_busy"].tolist() == [
        0,
        2,
        2,
        0,
        0,
        0,
        4,
        4,
        0,
        0,
    ]  # service goes on without units
    assert out["completed"].tolist() == [0, 0, 0, 2, 2, 2, 2, 2, 6, 6]
    assert out["clerk_use"].tolist() == [0, 1, 1, 0, 0, 0, 1, 1, 0, 0]
    assert out["desk_wait"][-1] == pytest.approx(4 * 5 / 6)
    assert out["mean_duration"][-1] == pytest.approx((2 * 2.5 + 4 * 7.5) / 6)


def test_line_is_strict_and_patience_ends_exactly() -> None:
    # One unit serves for 1; the second waits exactly as long as patience allows, the others leave.
    group = {
        "arrivals": 0,
        "initial": 4,
        "resources": {"clerk": 1},
        "stages": [station(duration=1, patience=1)],
    }
    out = process(group, 3, dt=0.5)
    assert out["completed"][-1] == 2
    assert out["abandoned"].tolist() == [0, 0, 2, 2, 2, 2, 2]
    # The first in line needs both units, so the free one stays idle.
    group = {
        "arrivals": 0,
        "initial": 2,
        "resources": {"clerk": 2},
        "stages": [
            {"name": "check", "resource": "clerk", "duration": "1 + time", "next": {"big": 1}},
            {"name": "big", "resource": "clerk", "units": 2, "duration": 1},
        ],
    }
    out = process(group, 4)
    assert out["completed"].tolist() == [0, 0, 1, 2, 2]


# -- both ----------------------------------------------------------------------------------


AGENTS = {
    "count": 200,
    "states": ["a", "b"],
    "attributes": {"x": {"next": "random_normal(-9, 9, 0, 1)"}},
    "transitions": [{"from": "a", "to": "b", "rate": 0.1}, {"from": "b", "to": "a", "after": 3}],
    "network": {"kind": "scale_free", "degree": 5},
}
PROCESS = {
    "arrivals": 2,
    "resources": {"clerk": 2},
    "stages": [station(patience="random_uniform(0, 3)", next={"exit": 2, "desk": 1})],
}


@pytest.mark.parametrize(("section", "group"), [("agents", AGENTS), ("processes", PROCESS)])
def test_seed_decides_the_result(section: str, group: dict[str, Any]) -> None:
    one, same, other = (simulate(section, group, 50, seed=s) for s in (4, 4, 5))
    assert all(np.array_equal(one[k], same[k]) for k in one)
    assert any(not np.array_equal(one[k], other[k]) for k in one)


def test_reads_are_minimal_and_exclude_the_clock() -> None:
    group = {
        "count": "n0",
        "attributes": {"x": {"initial": "start", "rate": "time + time_step + pi + speed"}},
    }
    constants = {"n0": 1, "start": 2, "speed": 3}
    (found,), _ = plan("agents", group, constants=constants)
    assert (found.start_reads, found.reads) == (("n0", "start"), ("speed",))
    (found,), _ = plan("agents", {**group, "arrivals": 1}, constants=constants)
    assert set(found.reads) == {"start", "speed"}
    (found,), _ = plan("processes", PROCESS)
    assert found.start_reads == ()


def test_all_mistakes_are_reported_at_once() -> None:
    group = {
        "count": "index",
        "attributes": {
            "time": 1,
            "in_a": 1,
            "p": "q",
            "q": "p",
            "x": {"initial": "pop", "rate": "pop[east]"},
        },
        "states": ["a", "b", "count"],
        "transitions": [
            {"from": "a", "to": "b", "rate": "nothing + smooth(x, 2)"},
            {"from": "a", "to": "b", "after": "random_exponential(1, 2)", "set": {"x": "foo(1)"}},
            {"from": "a", "to": "b", "when": "table > 1 +"},
        ],
        "departures": "table",
    }
    plans, issues = plan(
        "agents",
        group,
        dimensions={"region": ["north", "south"]},
        constants={"pop": {"dims": ["region"], "value": [1, 10]}},
        lookups={"table": [[0, 0], [1, 100]]},
    )
    assert plans == []
    expected = {
        "count": "belongs to single agents",
        "attributes.time": "reserved",
        "attributes.in_a": "already has a meaning",
        "attributes.x.initial": "add [region]",
        "attributes.x.rate": "'east' cannot index",
        "transitions.0.rate": "unknown variable 'nothing'",
        "transitions.1.after": "takes 1 argument(s), got 2",
        "transitions.1.set.x": "unknown function or lookup 'foo'",
        "transitions.2.when": "cannot parse",
        "departures": "must be called",
        "": "two results would be called 'count'",
    }
    for path, text in expected.items():
        full = f"agents.g.{path}".rstrip(".")
        assert any(i.path == full and text in i.message for i in issues), (path, issues)
    assert any("smooth remembers" in i.message for i in issues)
    assert any("depend on each other" in i.message for i in issues)

    wrong = {
        "arrivals": "x",
        "resources": {"clerk": "delay1(1, 2)"},
        "stages": [station(duration="index", patience="min(1)", next={"exit": "y"})],
    }
    plans, issues = plan("processes", wrong)
    assert plans == []
    assert [i.path.removeprefix("processes.g.") for i in issues] == [
        "arrivals",
        "resources.clerk",
        "stages.0.duration",
        "stages.0.patience",
        "stages.0.next.exit",
    ]
    assert all(isinstance(i, Issue) for i in issues)


@pytest.mark.parametrize(
    ("section", "group", "message"),
    [
        ("agents", two_states(rate="1 - time"), r"transitions\.0\.rate \('1 - time'\) gives -1 at"),
        ("agents", two_states(after="0 - 1"), r"transitions\.0\.after"),
        ("agents", two_states(after="ln(0 - 1)"), r"transitions\.0\.after .* gives nan"),
        ("agents", {"count": -1}, r"agents\.g\.count"),
        ("agents", {"count": 101, "max_count": 100}, "max_count"),
        ("agents", {"arrivals": 90, "max_count": 200}, r"max_count \(200\)"),
        ("agents", {"arrivals": 1e30}, "max_count"),
        ("agents", {"attributes": {"x": {"rate": "1 / (time - 2)"}}}, r"attributes\.x\.rate .* 2"),
        ("agents", {"attributes": {"x": "1 / 0"}}, "division by zero"),
        ("processes", {**PROCESS, "arrivals": "0 - 1"}, r"processes\.g\.arrivals"),
        ("processes", {**PROCESS, "resources": {"clerk": "0 - 1"}}, r"resources\.clerk"),
        ("processes", {**PROCESS, "arrivals": 99, "max_in_system": 50}, "max_in_system"),
        ("processes", {**PROCESS, "stages": [station(duration="0 - 1")]}, r"stages\.0\.duration"),
        ("processes", {**PROCESS, "stages": [station(next={"exit": 0})]}, "all shares of 'desk'"),
        (
            "processes",
            {**PROCESS, "stages": [station(duration=0, next={"desk": 1})]},
            "without duration",
        ),
    ],
)
def test_impossible_numbers_stop_the_run(section: str, group: dict[str, Any], message: str) -> None:
    with pytest.raises(SimulationError, match=message):
        simulate(section, group, 10)
