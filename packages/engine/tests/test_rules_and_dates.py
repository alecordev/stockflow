"""Rules and dates become ordinary variables and numbers when a model is compiled."""

import pytest

from stockflow import compile_model, dumps, loads, run
from stockflow.dates import UNITS, labels, to_date, to_time
from stockflow.errors import ModelError
from stockflow.simulate import run_batch, with_decisions

FILL = """
name: tank
time: {stop: 20, step: 0.5, unit: day, origin: 2024-01-01}
constants: {rate: 1, full: 5, slow: 0}
stocks: {water: {initial: 0, net_flow: rate}}
"""


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("time", [0, 1.5, -3.25, 17])
def test_dates_and_times_are_inverse(unit, time):
    moment = to_date(time, "2024-01-31", unit)
    assert to_time(moment, "2024-01-31", unit) == pytest.approx(time, abs=1e-6)


def test_months_follow_the_calendar():
    assert labels([0, 1, 2, 13], "2024-01-31", "months") == [
        "2024-01-31", "2024-02-29", "2024-03-31", "2025-02-28",
    ]  # fmt: skip
    assert labels([0.5], "2024-01-01", "day") == ["2024-01-01T12:00"]
    assert labels([1e9], "2024-01-01", "year") is None


def test_dates_in_a_model():
    text = FILL + (
        "data: {seen: {times: [2024-01-03, 2024-01-05], values: [1, 3]}}\n"
        "auxiliaries: {late: 1 if time >= date(2024, 1, 11) else 0}\n"
    ).replace("late: 1 if time >= date(2024, 1, 11) else 0", 'late: "time >= date(2024, 1, 11)"')
    model = compile_model(loads(text))
    assert model.model.data["seen"].numbers == [2, 4]
    frame = run(model).frame
    assert frame["seen"][3] == 2
    assert frame.index[frame["late"] > 0][0] == 10
    # The document keeps its dates.
    assert "2024-01-03" in dumps(model.source)
    assert loads(dumps(model.source)) == model.source


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("origin: 2024-01-01", "origin: soon"), "not a date"),
        (("unit: day", "unit: lap"), "unit of the calendar"),
        ((", origin: 2024-01-01", ""), "needs? time.origin"),
    ],
)
def test_mistakes_with_dates_are_explained(change, message):
    text = FILL + "data: {seen: {times: [2024-01-03, 2024-01-05], values: [1, 3]}}\n"
    with pytest.raises(ModelError, match=message):
        compile_model(loads(text.replace(*change)))


def test_a_rule_acts_from_the_next_step_until_its_end():
    rule = (
        "rules: {stop: {when: water >= full and time < 9, until: time >= 9, set: {rate: slow}}}\n"
    )
    frame = run(compile_model(loads(FILL + rule))).frame
    active = frame.index[frame["stop_active"] > 0]
    assert (active[0], active[-1]) == (5.5, 9)
    assert frame["water"][9] == 5.5  # half a step more than the threshold
    assert frame["water"][20] == 5.5 + 10.5
    assert frame["rate_in_force"][7] == 0


@pytest.mark.parametrize("method", ["euler", "heun", "rk4", "rk45", "stiff"])
def test_rules_do_not_depend_on_the_method(method):
    text = FILL.replace("unit: day", f"unit: day, method: {method}")
    rule = "rules: {stop: {when: water >= 5 and time < 6, at_least: 4, set: {rate: 0}}}\n"
    frame = run(compile_model(loads(text + rule))).frame
    active = frame.index[frame["stop_active"] > 0]
    assert (active[0], active[-1]) == (5.5, 9)  # 4 days: from 5.5 until 9.5
    assert frame["water"][20] == pytest.approx(16)


def test_the_later_rule_wins_and_thresholds_are_constants():
    rules = """
rules:
  first: {when: time >= 2, set: {rate: 2}}
  second: {when: time >= full, set: {rate: rate * 10}}
"""
    model = compile_model(loads(FILL + rules))
    frame = run(model).frame
    assert list(frame["rate_in_force"][[1, 3, 8]]) == [1, 2, 10]
    changed = run(model, {"full": 10}).frame
    assert changed["rate_in_force"][8] == 2
    # Machine code and changes during the run treat them alike.
    _, values = run_batch(model, {"full": [5.0, 10.0]}, ["water"])
    assert values[-1, 0].tolist() == [frame["water"].iloc[-1], changed["water"].iloc[-1]]
    decided = run(with_decisions(model, {"rate": [[0, 3]]})).frame
    assert list(decided["rate_in_force"][[1, 3, 8]]) == [3, 2, 30]


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ("{when: water > 1, set: {water: 1}}", "not a constant"),
        ("{when: nothing > 1, set: {rate: 1}}", "unknown variable 'nothing'"),
        ("{when: water > 1, set: {}}", "at least 1"),
    ],
)
def test_mistakes_in_rules_are_explained(rule, message):
    with pytest.raises(ModelError, match=message):
        compile_model(loads(FILL + f"rules: {{stop: {rule}}}\n"))


def test_studies_and_presentation_are_checked():
    text = (
        FILL
        + """
dimensions: {region: [north, south]}
auxiliaries: {level: {dims: [region], equation: water}}
scenarios: {fast: {set: {rate: 2}}}
forecasts: {f: {calibration: none, cutoffs: [50]}}
discovery: {d: {outcome: {variable: rate, min: 1}, parameters: {water: {min: 0, max: 1}}}}
information:
  i:
    options: [base, fast]
    objective: {variable: water, goal: maximize}
    uncertain: {rate: {min: 0, max: 1}}
maps: {m: {dimension: region, places: {north: [0, 0]}, color: water}}
dashboards: {b: {charts: ["4", nothing], decisions: [water]}}
"""
    )
    with pytest.raises(ModelError) as caught:
        compile_model(loads(text))
    messages = "\n".join(map(str, caught.value.issues))
    for part in (
        "unknown calibration 'none'", "50 is not inside the run", "'rate' is not a simulated",
        "'water' is not a constant", "'fast' fixes the uncertain rate", "no place for south",
        "not a variable with the dimension region", "there is no chart 4", "variable 'nothing'",
    ):  # fmt: skip
        assert part in messages


def test_flows_between_elements_of_two_equal_dimensions():
    text = """
name: moves
dimensions: {from_: [a, b], to_: [a, b], other: [a, c]}
constants: {size: {dims: [from_], value: [1, 3]}}
auxiliaries: {move: {dims: [from_, to_], equation: "10 * size[from_] + size[to_]"}}
"""
    frame = run(compile_model(loads(text))).frame
    assert frame.iloc[0].to_dict() == {
        "move[a,a]": 11, "move[a,b]": 13, "move[b,a]": 31, "move[b,b]": 33,
    }  # fmt: skip
    with pytest.raises(ModelError, match="cannot index"):
        compile_model(loads(text.replace("to_]", "other]")))
