import json

import numpy as np
import pandas as pd
import pytest

from stockflow.analysis import run_sensitivity
from stockflow.charts import build_figures, draw_plotly, render
from stockflow.decisions import run_calibration, run_policy, run_tests
from stockflow.discovery import run_discovery
from stockflow.forecast import run_forecast
from stockflow.information import run_information
from stockflow.mathml import to_mathml
from stockflow.report import html_report
from stockflow.results import (
    MAX_DRAWS,
    RunOutput,
    from_calibration,
    from_discovery,
    from_forecast,
    from_information,
    from_policy,
    from_sensitivity,
    from_simulations,
    from_tests,
    payload,
    variable_info,
)
from stockflow.schema import PolicySpec
from stockflow.simulate import run, run_scenarios

MODEL = {
    "title": "Fish <b>",
    "time": {"stop": 20, "step": 0.25, "unit": "year", "method": "rk4"},
    "constants": {
        "growth": {"value": 0.5, "range": [0, 1]},
        "capacity": {"value": 1000, "unit": "fish"},
        "effort": {"value": 0.1},
        "price": {"value": 3, "unit": "$/fish"},
    },
    "stocks": {
        "fish": {"initial": 100, "inflows": ["births"], "outflows": ["catch"], "unit": "fish"}
    },
    "flows": {
        "births": {"equation": "growth * fish * (1 - fish / capacity)", "unit": "fish/year"},
        "catch": {"equation": "effort * fish", "unit": "fish/year"},
    },
    "auxiliaries": {"income": {"equation": "price * catch", "unit": "$/year"}},
    "data": {"survey": {"times": [1, 5, 9, 13, 17], "values": [140, 430, 700, 780, 800]}},
    "sensitivity": {
        "shares": {
            "method": "sobol",
            "runs": 60,
            "parameters": {"growth": {"min": 0.2, "max": 0.8}, "effort": {"min": 0, "max": 0.3}},
            "outputs": ["fish", "income"],
        }
    },
    "calibration": {
        "c": {
            "observations": [{"variable": "fish", "data": "survey"}],
            "parameters": {"growth": {"min": 0, "max": 2}, "capacity": {"min": 500, "max": 2000}},
            "samples": 2400,
        }
    },
    "policies": {
        "p": {
            "objectives": [
                {"variable": "income", "goal": "maximize", "reduce": "mean"},
                {"variable": "fish", "goal": "maximize", "label": "Fish $ left"},
                {"variable": "catch", "goal": "maximize", "reduce": "integral"},
            ],
            "parameters": {"effort": [0, 0.5]},
            "population": 12,
            "generations": 5,
        }
    },
    "scenarios": {"quota": {"title": "High quota", "set": {"effort": 0.4}}},
    "forecasts": {"f": {"calibration": "c", "cutoffs": [10], "horizon": 8}},
    "discovery": {
        "d": {
            "outcome": {"variable": "fish", "min": 700},
            "parameters": {"growth": {"min": 0.2, "max": 0.8}, "effort": {"min": 0, "max": 0.3}},
            "runs": 200,
        }
    },
    "information": {
        "i": {
            "options": ["base", "quota"],
            "objective": {"variable": "income", "goal": "maximize", "reduce": "integral"},
            "uncertain": {"growth": {"min": 0.05, "max": 0.8}},
            "runs": 200,
        }
    },
    "tests": {"alive": "fish > 0", "small": {"title": "Fish <i>few</i>", "check": "fish < 300"}},
}
BASE = {"kind", "model", "time", "variables", "charts", "maps"}


def outputs(model):
    definition = model.model
    return {
        "sobol": lambda: from_sensitivity(
            model, run_sensitivity(model, definition.sensitivity["shares"])
        ),
        "calibrate": lambda: from_calibration(
            model, run_calibration(model, definition.calibration["c"])
        ),
        "policy": lambda: from_policy(model, run_policy(model, definition.policies["p"])),
        "test": lambda: from_tests(model, run_tests(model)),
        "forecast": lambda: from_forecast(model, run_forecast(model, definition.forecasts["f"])),
        "discover": lambda: from_discovery(model, run_discovery(model, definition.discovery["d"])),
        "information": lambda: from_information(
            model, run_information(model, definition.information["i"])
        ),
    }


@pytest.fixture
def results(make):
    return outputs(make(**MODEL))


@pytest.mark.parametrize(
    "kind", ["sobol", "calibrate", "policy", "test", "forecast", "discover", "information"]
)
def test_new_kinds_are_stored_drawn_and_reported(tmp_path, results, kind):
    output = results[kind]()
    loaded = RunOutput.load(output.save(tmp_path))
    before, after = payload(output, max_points=40), payload(loaded, max_points=40)
    assert json.dumps(before, allow_nan=False) == json.dumps(after, allow_nan=False)
    assert len(after["time"]["values"]) <= 40
    assert len(loaded.main_table)
    figures = build_figures(loaded)
    for figure in figures:
        for engine in ("matplotlib", "seaborn"):
            assert render(figure, "svg", "dark", engine).startswith(b"<?xml")
        assert draw_plotly(figure, "dark", animate=True).data
    page = html_report(loaded, equations=[{"label": "a", "text": "1 < 2", "latex": r"\odd"}])
    assert "Fish &lt;b&gt;" in page
    assert "<code>1 &lt; 2</code>" in page
    assert '<script src="http' not in page


def test_sobol_payload(results):
    data = payload(results["sobol"](), ["fish"])
    assert data.keys() == BASE | {
        "runs", "failed_runs", "bands", "samples", "influence", "sobol",
    }  # fmt: skip
    assert data["runs"] == 64 * 4
    assert data["sobol"].keys() == {"fish"}
    keys = {"first", "first_low", "first_high", "total", "total_low", "total_high"}
    assert data["sobol"]["fish"]["growth"].keys() == keys
    assert len(data["samples"]["finals"]["fish"]) == 128


def test_calibration_payload(results):
    data = payload(results["calibrate"](), max_points=30)
    assert data.keys() == BASE | {
        "evaluations", "acceptance", "parameters", "converged", "samples", "observations",
        "bands", "datasets",
    }  # fmt: skip
    keys = {"mean", "sd", "p05", "p50", "p95", "best", "before", "rhat", "ess"}
    assert data["parameters"]["growth"].keys() == keys
    assert data["parameters"]["growth"]["before"] == 0.5
    assert len(data["samples"]["growth"]) == MAX_DRAWS
    (seen,) = data["observations"]
    assert (seen["variable"], seen["data"]) == ("fish", "survey")
    survey = MODEL["data"]["survey"]
    pairs = zip(survey["times"], survey["values"], strict=True)
    assert seen["points"] == [list(pair) for pair in pairs]
    assert data["bands"].keys() == {"fish"}
    assert len(data["bands"]["fish"]["p50"]) == len(data["time"]["values"])
    assert [d["name"] for d in data["datasets"]] == ["base", "best"]


def test_policy_payload(results):
    data = payload(results["policy"]())
    assert data.keys() == BASE | {
        "evaluations", "futures", "measure", "objectives", "baseline", "front", "feasible",
        "balanced", "datasets",
    }  # fmt: skip
    assert [o["label"] for o in data["objectives"]] == ["Mean income", "Fish $ left", "Total catch"]
    assert data["objectives"][1]["reduce"] == "final"
    assert len(data["baseline"]) == 3
    chosen = data["front"][data["balanced"]]
    assert chosen["parameters"].keys() == {"effort"}
    balanced = data["datasets"][1]
    assert balanced["name"] == "balanced"
    # The front holds the same numbers as the run that is shown for it.
    assert balanced["summary"]["income"]["mean"] == pytest.approx(chosen["objectives"][0])
    assert balanced["summary"]["fish"]["final"] == pytest.approx(chosen["objectives"][1])


def test_test_payload(results):
    data = payload(results["test"]())
    assert data.keys() == BASE | {"passed", "failed", "tests"}
    assert data["failed"] == 1
    found = {t["name"]: t for t in data["tests"]}
    assert found["alive"] == {
        "name": "alive", "title": "Alive", "automatic": False, "passed": True, "message": "",
        "time": None,
    }  # fmt: skip
    # Logistic growth: 800 / (1 + 7 exp(-0.4 t)) passes 300 at t = 3.6, so first saved at 3.75.
    assert found["small"]["time"] == 3.75
    assert "fish = 312.2" in found["small"]["message"]


def test_front_of_two_goals_is_one_panel_and_infeasible_is_said(make):
    spec = PolicySpec.model_validate(
        {
            "objectives": [
                {"variable": "income", "goal": "maximize"},
                {"variable": "fish", "goal": "maximize"},
            ],
            "constraints": [{"variable": "fish", "min": 5000}],
            "parameters": {"effort": [0, 0.5]},
            "population": 8,
            "generations": 2,
        }
    )
    model = make(**MODEL)
    output = from_policy(model, run_policy(model, spec))
    figure = build_figures(output)[0]
    assert len(figure.panels) == 1
    assert "No policy" in figure.panels[0].note
    assert "No policy meets" in html_report(output)


def test_agents_and_processes_are_described(make):
    model = make(
        time={"stop": 2, "step": 1, "unit": "day"},
        agents={"person": {"count": 5, "states": ["well", "ill"], "initial_state": "well"}},
        processes={"desk": {"arrivals": 3, "stages": [{"name": "talk", "duration": 0.1}]}},
    )
    info = {v["id"]: v for v in variable_info(model.model, model.outputs)}
    assert info["person_well"]["kind"] == "agent"
    assert info["desk_talk_wait"]["kind"] == "process"
    assert info["desk_talk_wait"]["unit"] == "day"
    assert run(model).frame["person_well"].tolist() == [5, 5, 5]


def test_latex_becomes_mathml():
    assert to_mathml(r"\frac{a}{2}") == (
        '<math displaystyle="true"><mrow><mfrac><mrow><mi>a</mi></mrow>'
        "<mrow><mn>2</mn></mrow></mfrac></mrow></math>"
    )
    cases = to_mathml(r"\begin{cases} 1 & x \ge 2 \\ 0 & \text{otherwise} \end{cases}")
    assert cases.count("<mtr>") == 2
    assert cases.count("<mtd") == 4
    assert "≥" in cases
    assert "<msubsup>" in to_mathml(r"x_{i}^2")
    assert "<munder>" in to_mathml(r"\sum_{i} x_i")
    assert "prey_births" in to_mathml(r"\mathrm{prey\_births}")
    assert "&lt;script&gt;" in to_mathml(r"\text{<script>}")
    for unknown in (r"\href{javascript:x}{y}", r"\frac{a}", r"\begin{tikz}\end{tikz}", "a}"):
        assert to_mathml(unknown) is None


def test_equations_of_the_examples_are_typeset(examples):
    from stockflow import symbolic
    from stockflow.compiler import compile_model
    from stockflow.loader import load

    for path in examples.glob("*.*"):
        if path.suffix == ".md":
            continue
        for item in symbolic.equations(compile_model(load(path))):
            assert to_mathml(item["latex"]) is not None, item["latex"]


def test_shares_outside_the_unit_interval_stay_visible(results):
    figures = build_figures(results["sobol"]())
    panel = next(f for f in figures if f.id == "sobol-1").panels[0]
    assert [s.label for s in panel.series] == ["Alone", "With interactions"]
    low, high = draw_plotly(figures[3]).layout.xaxis.range
    assert low <= min(float(np.min(s.low)) for s in panel.series)
    assert high >= 1


def test_forecast_payload(results):
    output = results["forecast"]()
    data = payload(output)
    assert data.keys() == BASE | {"calibration", "checks", "scores", "warnings"}
    (found,) = data["checks"]
    assert found.keys() == {"from", "to", "converged", "parameters", "forecasts"}
    assert (found["from"], found["to"]) == (10, 18)
    (forecast,) = found["forecasts"]
    survey = MODEL["data"]["survey"]
    used = [time <= 10 for time in survey["times"]]
    points = zip(survey["times"], survey["values"], used, strict=True)
    assert [tuple(point.values()) for point in forecast["points"]] == list(points)
    assert forecast["score"].keys() == {
        "points", "rmse", "mae", "bias", "crps", "coverage_50", "coverage_90", "naive_rmse",
        "skill",
    }  # fmt: skip
    assert forecast["score"]["points"] == 2
    assert len(forecast["bands"]["p50"]) == len(data["time"]["values"])
    assert output.main_table is output.tables["bands"]


def test_discovery_payload(results):
    output = results["discover"]()
    data = payload(output)
    assert data.keys() == BASE | {
        "runs", "failed_runs", "outcome", "of_interest", "boxes", "path", "importance", "samples",
    }  # fmt: skip
    assert data["samples"].keys() == {"parameters", "outcome", "of_interest"}
    assert data["of_interest"] == sum(data["samples"]["of_interest"])
    assert data["outcome"]["min"] == 700
    box = data["boxes"][0]
    assert box.keys() == {"limits", "coverage", "density", "mass", "runs"}
    assert all(limit.keys() == {"min", "max", "p_value"} for limit in box["limits"].values())
    assert sum(data["importance"].values()) == pytest.approx(1)
    assert output.main_table is output.tables["samples"]


def test_information_payload(results):
    output = results["information"]()
    data = payload(output)
    assert data.keys() == BASE | {
        "runs", "failed_runs", "objective", "options", "chosen", "perfect", "parameters", "curves",
    }  # fmt: skip
    # An integral over years of $/year.
    assert data["objective"]["unit"] == "$"
    assert [o["title"] for o in data["options"]] == ["Base", "High quota"]
    assert sum(o["best_share"] for o in data["options"]) == pytest.approx(1)
    best = max(data["options"], key=lambda o: o["mean"])
    assert best["name"] == data["chosen"]
    known = data["parameters"]["growth"]
    assert 0 <= known["low"] <= known["value"] <= known["high"] <= data["perfect"]
    assert data["perfect"] > 0  # few fish are left by a high quota when they grow slowly
    assert known["share"] == pytest.approx(known["value"] / data["perfect"])
    curve = data["curves"]["growth"]
    assert {len(values) for values in curve["options"].values()} == {len(curve["x"])}
    assert output.main_table is output.tables["samples"]


# -- dates and maps ------------------------------------------------------------------------

TOWNS = {
    "time": {"stop": 40, "step": 1, "unit": "day", "origin": "2024-02-01"},
    "dimensions": {"town": ["a", "b"], "to_town": ["a", "b"]},
    "constants": {"rate": 0.1, "people": {"dims": ["town"], "value": {"a": 100, "b": 400}}},
    "stocks": {"ill": {"dims": ["town"], "initial": 1, "net_flow": "rate * ill[town]"}},
    "auxiliaries": {
        "total": "sum(ill[:])",
        "travel": {"dims": ["town", "to_town"], "equation": "ill[town] * people[to_town] / 500"},
    },
    "charts": [{"title": "Ill", "y": ["ill"]}],
    "maps": {
        "m": {
            "dimension": "town",
            "places": {"a": [0, 40], "b": [3, 42]},
            "color": "ill",
            "size": "people",
            "flows": "travel",
        }
    },
    "scenarios": {"slow": {"set": {"rate": 0.05}}},
    "sensitivity": {"s": {"runs": 20, "parameters": {"rate": {"min": 0, "max": 0.1}}}},
}


def simulated(model):
    return from_simulations(model, run_scenarios(model))


def test_dates_are_in_the_payload_and_next_to_every_time(tmp_path, make):
    model = make(**TOWNS)
    for output in (
        simulated(model),
        from_sensitivity(model, run_sensitivity(model, model.model.sensitivity["s"])),
    ):
        data = payload(RunOutput.load(output.save(tmp_path / output.meta["kind"])))
        assert data["time"]["dates"][0] == "2024-02-01"
        assert data["time"]["dates"][-1] == "2024-03-12"  # 2024 is a leap year
        assert len(data["time"]["dates"]) == len(data["time"]["values"])
        for table in output.tables.values():
            if "time" in table:
                place = list(table.columns).index("time")
                assert table.columns[place + 1] == "date"
                on_day_30 = table.loc[table["time"] == 30, "date"]
                assert set(on_day_30) <= {"2024-03-02"}
        figure = build_figures(output)[0]
        assert render(figure, "svg", "light", "matplotlib")
        assert str(draw_plotly(figure).data[0].x[0]).startswith("2024-02-01")


def test_a_variable_called_date_keeps_its_name(make):
    model = make(**{**TOWNS, "auxiliaries": {**TOWNS["auxiliaries"], "date": "time * 2"}})
    table = simulated(model).main_table
    assert table["date"].iloc[3] == 6
    assert table["calendar_date"].iloc[3] == "2024-02-04"


def test_no_origin_means_no_dates(make):
    time = {"stop": 4, "step": 1}
    output = simulated(make(**{**TOWNS, "time": time}))
    assert payload(output)["time"]["dates"] is None
    assert "date" not in output.main_table


def test_maps_are_shown_where_their_variables_are(make):
    model = make(**TOWNS)
    output = simulated(model)
    (shown,) = payload(output)["maps"]
    assert (shown["id"], shown["color"], shown["size"]) == ("m", "ill", "people")
    assert payload(output, ["total"])["maps"] == []
    figure = next(f for f in build_figures(output) if f.id == "map-m")
    first = figure.panels[0].map
    values = {place.label: (place.value, place.size) for place in first.places}
    row = output.tables["series"].query("time == 40").iloc[0]
    assert values == {"a": (row["ill[a]"], 0.25), "b": (row["ill[b]"], 1)}  # 100 : 400
    assert len(figure.panels) == 2  # one for each scenario, with one scale
    assert figure.panels[0].map.limits == figure.panels[1].map.limits
    for theme in ("light", "dark"):
        assert render(figure, "svg", theme, "seaborn").startswith(b"<?xml")
        assert draw_plotly(figure, theme).data
    tests = make(**{**TOWNS, "tests": {"ok": "total > 0"}})
    assert payload(from_tests(tests, run_tests(tests)))["maps"] == []


def test_results_of_the_version_before_dates_and_maps_still_load(tmp_path, make):
    folder = simulated(make(**{**TOWNS, "time": {"stop": 4, "step": 1}})).save(tmp_path)
    file = tmp_path / "result.json"
    meta = json.loads(file.read_text("utf-8"))
    for key in ("time_origin", "maps"):
        del meta[key]
    file.write_text(json.dumps(meta), "utf-8")
    old = RunOutput.load(folder)
    data = payload(old)
    assert data["maps"] == []
    assert data["time"]["dates"] is None
    assert [figure.id.startswith("map") for figure in build_figures(old)] == [False]
    assert "<html" in html_report(old)
    assert isinstance(old.main_table, pd.DataFrame)
