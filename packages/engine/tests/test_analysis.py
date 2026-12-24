import json

import numpy as np
import pytest

from stockflow.analysis import (
    draw_samples,
    evaluate,
    refine,
    run_optimization,
    run_sensitivity,
)
from stockflow.charts import build_figures, draw_plotly, render
from stockflow.compiler import compile_model
from stockflow.errors import Cancelled, ModelError
from stockflow.graph import build_graph
from stockflow.loader import load
from stockflow.report import chart_html, html_report
from stockflow.results import (
    RunOutput,
    from_optimization,
    from_sensitivity,
    from_simulations,
    payload,
    select_points,
)
from stockflow.schema import OptimizationSpec, SensitivitySpec
from stockflow.simulate import run, run_scenarios

LINEAR = {
    "time": {"start": 0, "stop": 10, "step": 1},
    "constants": {"a": 1, "b": 0},
    "stocks": {"x": {"inflows": ["f"]}},
    "flows": {"f": "a - (b - 0.3) ** 2"},
}


def test_samples_follow_their_distributions():
    spec = SensitivitySpec.model_validate(
        {
            "runs": 4000,
            "parameters": {
                "u": {"min": 2, "max": 4},
                "n": {"distribution": "normal", "mean": 5, "sd": 2, "min": 0},
                "t": {"distribution": "triangular", "min": 0, "mode": 1, "max": 5},
                "g": {"distribution": "lognormal", "mean": 0, "sd": 0.5},
            },
        }
    )
    samples = draw_samples(spec)
    assert samples["u"].mean() == pytest.approx(3, abs=0.01)
    assert samples["n"].min() >= 0
    assert samples["t"].mean() == pytest.approx(2, abs=0.01)
    assert np.median(samples["g"]) == pytest.approx(1, abs=0.01)


def test_sensitivity_bands_and_influence(make):
    spec = SensitivitySpec.model_validate(
        {"runs": 1000, "parameters": {"a": {"min": 0, "max": 2}, "b": {"min": 0.29, "max": 0.31}}}
    )
    result = run_sensitivity(make(**LINEAR), spec)
    last = result.bands["x"].iloc[-1]
    assert last["p50"] == pytest.approx(10, abs=0.05)
    assert last["p95"] == pytest.approx(19, abs=0.05)
    assert result.influence.loc["x", "a"] == pytest.approx(1, abs=0.01)
    assert abs(result.influence.loc["x", "b"]) < 0.1
    assert result.failed_runs == 0


def test_failed_runs_are_counted_not_fatal(make):
    model = make(constants={"c": 1}, stocks={"x": {"inflows": ["f"]}}, flows={"f": "sqrt(c)"})
    spec = SensitivitySpec.model_validate({"runs": 100, "parameters": {"c": {"min": -1, "max": 1}}})
    result = run_sensitivity(model, spec)
    assert result.failed_runs == 50
    assert len(result.finals) == 50


def test_optimizer_finds_the_maximum(make):
    spec = OptimizationSpec(goal="maximize", variable="x", parameters={"b": [-2, 2]})
    result = run_optimization(make(**LINEAR), spec)
    assert result.parameters["b"] == pytest.approx(0.3, abs=1e-3)
    assert result.value == pytest.approx(10, abs=1e-4)
    assert result.baseline == pytest.approx(9.1)
    assert result.evaluations <= 300


def test_calibration_recovers_known_parameters(make):
    model = make(
        time={"start": 0, "stop": 10, "step": 1},
        constants={"k": 0.5},
        data={"seen": {"times": list(range(11)), "values": [100 * 0.8**n for n in range(11)]}},
        stocks={"x": {"initial": 100, "net_flow": "-k * x"}},
    )
    spec = OptimizationSpec(goal="fit", variable="x", data="seen", parameters={"k": [0, 1]})
    assert run_optimization(model, spec).parameters["k"] == pytest.approx(0.2, abs=1e-4)


def test_graph_polarity_and_loops(examples):
    graph = build_graph(compile_model(load(examples / "predator-prey.yaml")))
    signs = {(e.source, e.target, e.type): e.polarity for e in graph.edges}
    assert signs["prey", "prey_births", "influence"] == "+"
    assert signs["prey", "prey_deaths", "flow"] == "-"
    assert signs["predator_births", "predators", "flow"] == "+"
    assert sorted(loop.polarity for loop in graph.loops) == ["B", "B", "B", "R", "R"]


def test_graph_sees_through_delays(make):
    graph = build_graph(
        make(
            constants={"target": 10},
            stocks={"x": {"initial": 1, "inflows": ["f"]}},
            flows={"f": "(target - smooth3(x, 5)) / 4"},
        )
    )
    signs = {(e.source, e.target): e.polarity for e in graph.edges}
    assert signs["x", "f"] == "-"
    assert signs["target", "f"] == "+"
    assert [loop.polarity for loop in graph.loops] == ["B"]


@pytest.mark.parametrize("kind", ["simulate", "sensitivity", "optimize"])
def test_outputs_store_chart_and_report(tmp_path, examples, kind):
    model = compile_model(load(examples / "epidemic.yaml"))
    if kind == "simulate":
        output = from_simulations(model, run_scenarios(model))
    elif kind == "sensitivity":
        spec = model.model.sensitivity["transmission"].model_copy(update={"runs": 40})
        output = from_sensitivity(model, run_sensitivity(model, spec))
    else:
        goal = model.model.optimization["calibrate"].model_copy(update={"max_evaluations": 30})
        output = from_optimization(model, run_optimization(model, goal))

    loaded = RunOutput.load(output.save(tmp_path))
    before, after = payload(output, max_points=100), payload(loaded, max_points=100)
    assert json.dumps(before, allow_nan=False) == json.dumps(after, allow_nan=False)
    assert len(after["time"]["values"]) <= 100
    figures = build_figures(loaded)
    assert figures
    for engine in ("matplotlib", "seaborn"):
        for figure in figures:
            assert render(figure, "svg", "dark", engine).startswith(b"<?xml")
    assert render(figures[0]).startswith(b"\x89PNG")
    assert draw_plotly(figures[0], animate=True).data
    page = html_report(loaded)
    assert "Epidemic with waning immunity" in page
    assert '<script src="http' not in page


def test_point_selection_keeps_spikes():
    values = np.zeros((10_000, 2))
    values[4321, 1] = 50
    rows = select_points(values, 200)
    assert len(rows) <= 200
    assert {0, 4321, 9999} <= set(rows.tolist())
    assert (np.diff(rows) > 0).all()


def test_payload_filters_by_base_name(examples):
    model = compile_model(load(examples / "regional-migration.yaml"))
    output = from_simulations(model, run_scenarios(model, ["base"]))
    data = payload(output, ["population"])
    names = [f"population[{r}]" for r in ("coast", "valley", "highlands")]
    assert list(data["datasets"][0]["series"]) == names
    with pytest.raises(ModelError):
        payload(output, ["nope"])


def test_constant_thresholds_become_reference_lines(examples):
    model = compile_model(load(examples / "drug-dosage.yaml"))
    output = from_simulations(model, run_scenarios(model))
    panels = build_figures(output)[0].panels
    assert [p.title for p in panels] == [""]
    assert [value for _, value in panels[0].references] == [800, 1000]
    figure = draw_plotly(build_figures(output)[0], animate=True)
    assert figure.layout.yaxis.range[1] > 1000


def test_a_plotly_chart_becomes_a_page(examples):
    model = compile_model(load(examples / "savings.toml"))
    figure = build_figures(from_simulations(model, run_scenarios(model)))[0]
    page = chart_html(draw_plotly(figure, "dark", animate=False), "dark")
    assert page.lower().startswith("<!doctype html>")
    assert "background:" in page


@pytest.mark.parametrize(
    ("reduce", "expected"), [("final", 10), ("integral", 50), ("max", 10), ("min", 0), ("mean", 5)]
)
def test_objectives_reduce_a_series(make, reduce, expected):
    model = make(
        time={"stop": 10, "step": 1},
        constants={"rate": 1},
        stocks={"level": {"initial": 0, "inflows": ["filling"]}},
        flows={"filling": "rate"},
    )
    spec = OptimizationSpec(
        goal="maximize", variable="level", reduce=reduce, parameters={"rate": (0, 2)},
        max_evaluations=30,
    )  # fmt: skip
    result = run_optimization(model, spec)
    assert result.baseline == pytest.approx(expected)
    assert result.value == pytest.approx(2 * expected, rel=0.01)


def _ishigami(make):
    return make(
        time={"stop": 1, "step": 1},
        constants={"a": 0, "b": 0, "c": 0},
        auxiliaries={"y": "sin(a) + 7 * sin(b) ** 2 + 0.1 * c ** 4 * sin(a)", "flat": "3"},
    )


def test_sobol_indices_of_the_ishigami_function(make):
    side = {"min": -np.pi, "max": np.pi}
    spec = SensitivitySpec.model_validate(
        {
            "method": "sobol",
            "runs": 4000,
            "parameters": {"a": side, "b": side, "c": side},
            "outputs": ["y", "flat"],
        }
    )
    result = run_sensitivity(_ishigami(make), spec)
    # Closed form of Ishigami and Homma (1990).
    first = 0.5 * (1 + 0.1 * np.pi**4 / 5) ** 2
    second, third = 7**2 / 8, 0.1**2 * np.pi**8 * (1 / 18 - 1 / 50)
    total = first + second + third
    table = result.sobol["y"]
    assert table["first"].to_numpy() == pytest.approx([first / total, second / total, 0], abs=0.02)
    assert table["total"].to_numpy() == pytest.approx(
        [(first + third) / total, second / total, third / total], abs=0.02
    )
    assert (table["first_low"] < table["first"]).all()
    assert (table["first"] < table["first_high"]).all()
    assert (table["total_low"] < table["total"]).all()
    assert table["total_high"].max() - table["total_low"].min() < 1
    assert (result.sobol["flat"] == 0).all().all()
    assert result.runs == 4096 * 5
    assert len(result.finals) == 4096 * 2
    assert result.finals["y"].mean() == pytest.approx(3.5, abs=0.05)


def test_sobol_intervals_cover_the_truth(make):
    # y = a + 2 b with equal ranges: 20% and 80% of the variance, no interactions.
    model = make(time={"stop": 1, "step": 1}, constants={"a": 0, "b": 0},
                 auxiliaries={"y": "a + 2 * b"})  # fmt: skip
    side = {"min": 0, "max": 1}
    for seed in range(5):
        spec = SensitivitySpec.model_validate(
            {"method": "sobol", "runs": 128, "seed": seed, "outputs": ["y"],
             "parameters": {"a": side, "b": side}}
        )  # fmt: skip
        table = run_sensitivity(model, spec).sobol["y"]
        for name, share in (("a", 0.2), ("b", 0.8)):
            for kind in ("first", "total"):
                assert table.loc[name, f"{kind}_low"] < share < table.loc[name, f"{kind}_high"]


def test_sobol_skips_failed_rows(make):
    model = make(constants={"c": 1}, stocks={"x": {"inflows": ["f"]}}, flows={"f": "sqrt(c)"})
    spec = SensitivitySpec.model_validate(
        {"method": "sobol", "runs": 256, "parameters": {"c": {"min": -1, "max": 3}}}
    )
    result = run_sensitivity(model, spec)
    assert 0 < result.failed_runs < result.runs
    assert result.sobol["x"].loc["c", "total"] == pytest.approx(1, abs=0.2)


def test_the_budget_is_never_exceeded(make):
    model = make(**LINEAR)
    for budget in (10, 37, 200):
        spec = OptimizationSpec(
            goal="maximize", variable="x", parameters={"b": [-2, 2], "a": [0, 1]},
            max_evaluations=budget,
        )  # fmt: skip
        seen: list[float] = []
        result = run_optimization(model, spec, progress=seen.append)
        assert result.evaluations == len(result.history) <= budget
        assert [n for n, _, _ in result.history] == list(range(1, result.evaluations + 1))
        assert result.value == max(v for _, v, _ in result.history)
        assert seen == sorted(seen)

    def stop(fraction: float) -> None:
        raise Cancelled

    with pytest.raises(Cancelled):
        run_optimization(model, spec, progress=stop)


def test_a_fit_recovers_three_parameters_exactly(make):
    true = {"r": 0.413, "K": 87.3, "x0": 4.21}
    sections = {
        "time": {"stop": 30, "step": 0.25, "method": "rk4"},
        "constants": {"r": 0.2, "K": 100, "x0": 10},
        "stocks": {"x": {"initial": "x0", "net_flow": "r * x * (1 - x / K)"}},
    }
    series = run(make(**sections), true).frame["x"].iloc[::8]
    data = {"seen": {"times": series.index.tolist(), "values": series.tolist()}}
    spec = OptimizationSpec(
        goal="fit", variable="x", data="seen",
        parameters={"r": [0, 2], "K": [10, 500], "x0": [0.1, 50]},
    )  # fmt: skip
    result = run_optimization(make(**sections, data=data), spec)
    assert result.parameters == pytest.approx(true, rel=1e-6)
    assert result.value < 1e-6


def test_noise_is_the_same_for_every_candidate(make):
    model = make(
        time={"stop": 5, "step": 1},
        constants={"x": 0},
        auxiliaries={"y": "random_normal(-9, 9, 0, 1) - (x - 1) ** 2"},
    )
    spec = OptimizationSpec(
        goal="maximize", variable="y", reduce="mean", parameters={"x": [-3, 3]}
    )  # fmt: skip
    result = run_optimization(model, spec)
    assert result.parameters["x"] == pytest.approx(1, abs=1e-4)
    # What the search saw is what the run shows.
    assert result.value == pytest.approx(result.runs[1].frame["y"].mean())


def test_local_search_handles_curved_valleys_and_kinks():
    def search(function, start):
        rng = np.random.default_rng(1)
        begin = np.array(start)
        return refine(function, begin, float(function(begin[None])[0]), np.zeros(2), np.ones(2),
                      0.1, rng, rounds=400)[0]  # fmt: skip

    def valley(p):  # Rosenbrock, scaled so that the minimum (1, 1) lies at (0.5, 0.5)
        x, y = (4 * p - 1).T
        return 100 * (y - x**2) ** 2 + (1 - x) ** 2

    assert search(valley, [0.65, 0.8]) == pytest.approx([0.5, 0.5], abs=1e-6)

    def kink(p):
        return np.abs(p[:, 0] - 0.4) + 3 * np.abs(p[:, 1] - 0.3)

    assert search(kink, [0.5, 0.5]) == pytest.approx([0.4, 0.3], abs=1e-6)
    # The best allowed point when the minimum lies outside.
    corner = search(lambda p: p.sum(axis=1), [0.5, 0.5])
    assert corner == pytest.approx([0, 0], abs=1e-9)


def test_every_future_has_noise_that_can_be_repeated(make):
    model = make(
        time={"stop": 1, "step": 0.5},
        constants={"shift": 0},
        stocks={"x": {"initial": "shift", "noise": "1"}},
    )
    seen = []

    def finals(shift, seed=None):
        samples = {"shift": np.full(500, float(shift))}
        return evaluate(
            model, samples, ["x"], lambda _, v: v[-1], seed=seed, progress=seen.append, futures=None
        ).ravel()

    first = finals(0)
    assert len(np.unique(first)) == 500
    assert finals(3) == pytest.approx(first + 3)  # the same futures
    assert not np.allclose(finals(0, seed=99), first)
    assert seen[-1] == 1


def test_parts_of_many_runs_do_not_share_their_noise(make, monkeypatch):
    from stockflow import analysis

    model = make(
        time={"stop": 1, "step": 0.5},
        constants={"shift": 0},
        stocks={"x": {"initial": "shift", "noise": "1"}},
    )
    monkeypatch.setattr(analysis, "_CHUNK_CELLS", 30)  # ten runs at a time
    values = evaluate(
        model, {"shift": np.zeros(95)}, ["x"], lambda _, v: v[-1], futures=None
    ).ravel()
    assert len(np.unique(values)) == 95
