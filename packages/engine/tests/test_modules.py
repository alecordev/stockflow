import pytest

from stockflow.errors import ModelError
from stockflow.graph import build_graph
from stockflow.modules import rename
from stockflow.simulate import run
from stockflow.units import check_units

TANK = {
    "inputs": ["supply"],
    "constants": {"drain_time": 5},
    "stocks": {"water": {"initial": 10, "inflows": ["filling"], "outflows": ["draining"]}},
    "flows": {"filling": "supply", "draining": "water / drain_time"},
}
UPPER = {"use": "tank", "inputs": {"supply": "rain"}, "set": {"drain_time": 8}}
LOWER = {"use": "tank", "label": "Lower lake", "inputs": {"supply": "upper.draining"}}


def test_modules_equal_the_model_written_out(make):
    modular = make(
        templates={"tank": TANK},
        modules={"upper": UPPER, "lower": LOWER},
        constants={"rain": 2},
        stocks={"sea": {"inflows": ["lower.draining"]}},
        auxiliaries={"total": "upper.water + lower.water"},
        charts=[{"title": "Water", "y": ["upper.water", "sea"]}],
        scenarios={"slow": {"set": {"lower.drain_time": 50}}},
        layout={"upper": [0, 0], "lower.water": [10, 10]},
    )
    flat = make(
        constants={"rain": 2},
        stocks={
            "a": {"initial": 10, "net_flow": "rain - a / 8"},
            "b": {"initial": 10, "net_flow": "a / 8 - b / 5"},
        },
    )
    found, expected = run(modular).frame, run(flat).frame
    assert found["upper_water"].tolist() == pytest.approx(expected["a"].tolist())
    assert found["lower_water"].tolist() == pytest.approx(expected["b"].tolist())
    assert found["total"].iloc[0] == 20
    assert modular.model.charts[0].y == ["upper_water", "sea"]
    assert modular.model.stocks["lower_water"].label == "Lower lake: water"
    assert modular.constants["upper_drain_time"] == 8
    assert modular.source.modules.keys() == {"upper", "lower"}
    slow = run(modular, modular.model.scenarios["slow"].set).frame
    assert slow["lower_water"].iloc[-1] > found["lower_water"].iloc[-1]


def test_all_mistakes_in_modules_are_reported(make):
    with pytest.raises(ModelError) as caught:
        make(
            templates={"tank": TANK},
            modules={
                "a": {"use": "tank"},
                "b": {"use": "pump"},
                "c": {"use": "tank", "inputs": {"supply": "1", "salt": "2"}, "set": {"water": 1}},
            },
            auxiliaries={"c_water": "1", "d": "nowhere.water"},
        )
    text = str(caught.value)
    for part in (
        "needs the input 'supply'",
        "unknown template 'pump'",
        "has no input 'salt'",
        "'water' is not a constant",
        "define 'c_water' a second time",
        "'nowhere' in 'nowhere.water'",
    ):
        assert part in text


def test_rename_leaves_numbers_and_subscripts_alone():
    text = "1.5e3*x + x2 + x[x, :] + f(x) + 2.*a . x if x > .5 else exp(x)"
    changed = rename(text, lambda name: f"<{name}>")
    assert changed == (
        "1.5e3*<x> + <x2> + <x>[x, :] + <f>(<x>) + 2.*<a.x> if <x> > .5 else <exp>(<x>)"
    )


def test_names_of_results_cannot_clash(make):
    with pytest.raises(ModelError, match="'people_count' has the name of something else"):
        make(agents={"people": {"count": 5}}, constants={"people_count": 1})


def test_agents_exchange_values_with_stocks(make):
    model = make(
        time={"stop": 50, "step": 0.1},
        constants={"rate": 0.2},
        agents={
            "part": {
                "count": 4000,
                "states": ["good", "broken"],
                "initial_state": "good",
                "transitions": [{"from": "good", "to": "broken", "rate": "rate * (level < 1000)"}],
            }
        },
        stocks={"level": {"inflows": ["breaking"]}},
        flows={"breaking": "part.good_to_broken"},
        auxiliaries={"share": "part.broken / part.count"},
    )
    frame = run(model).frame
    # Agents stop breaking when the stock, fed by the agents, passes 1000.
    assert frame["part_broken"].iloc[-1] == pytest.approx(frame["level"].iloc[-1])
    assert 1000 <= frame["level"].iloc[-1] < 1300
    assert (frame["part_good"] + frame["part_broken"] == 4000).all()
    assert run(model).frame.equals(frame)


def test_graph_and_units_understand_modules_agents_and_noise(make):
    model = make(
        time={"unit": "day", "stop": 5},
        templates={"tank": TANK},
        modules={"upper": UPPER},
        constants={"rain": 2},
        agents={
            "person": {
                "count": 10,
                "states": ["well", "ill"],
                "transitions": [{"from": "well", "to": "ill", "rate": "rain / 100"}],
            }
        },
        stocks={"cost": {"unit": "euro", "net_flow": "person.ill * 1", "noise": "cost"}},
    )
    graph = build_graph(model)
    links = {(e.source, e.target) for e in graph.edges}
    assert {("rain", "upper_supply"), ("rain", "person_ill"), ("person_ill", "cost")} <= links
    kinds = {n.id: n.kind for n in graph.nodes}
    assert (kinds["upper_water"], kinds["person_ill"]) == ("stock", "agent")
    assert [i.path for i in check_units(model.source)] == ["stocks.cost.noise"]
