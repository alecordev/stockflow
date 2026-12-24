import json
from unittest.mock import create_autospec

from typer.testing import CliRunner

from stockflow import continuation, standalone
from stockflow.cli import app

runner = CliRunner()


def test_run_writes_data_charts_and_report(tmp_path, examples):
    source = str(examples / "savings.toml")
    result = runner.invoke(app, ["run", source, "-o", str(tmp_path), "--set", "interest_rate=0"])
    assert result.exit_code == 0, result.output
    names = {p.name for p in tmp_path.iterdir()}
    assert {"result.json", "series.parquet", "data.csv", "chart-1.png", "report.html"} <= names
    datasets = json.loads((tmp_path / "result.json").read_text("utf-8"))["datasets"]
    assert datasets[-1]["name"] == "custom"


def test_convert_validate_and_graph(tmp_path, examples):
    target = str(tmp_path / "x.toml")
    source = str(examples / "epidemic.yaml")
    assert runner.invoke(app, ["convert", source, "-o", target]).exit_code == 0
    assert runner.invoke(app, ["validate", target]).exit_code == 0
    assert "loops" in runner.invoke(app, ["graph", target]).output
    assert json.loads(runner.invoke(app, ["schema"]).output)["title"] == "Model"


def test_errors_are_short_and_fail(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: bad\nflows: {f: nope}\n")
    result = runner.invoke(app, ["validate", str(bad)])
    assert result.exit_code == 1
    assert "unknown variable 'nope'" in result.output
    assert "Traceback" not in result.output


def test_sensitivity_and_optimize(tmp_path, examples):
    source = str(examples / "predator-prey.yaml")
    result = runner.invoke(app, ["sensitivity", source, "-o", str(tmp_path / "s")])
    assert result.exit_code == 0, result.output
    assert "runs succeeded" in result.output
    assert (tmp_path / "s" / "bands.parquet").exists()
    result = runner.invoke(app, ["optimize", source, "most_predators", "-o", str(tmp_path / "o")])
    assert result.exit_code == 0, result.output
    assert "baseline" in result.output
    assert (tmp_path / "o" / "history.parquet").exists()


def test_vensim_files_convert_with_warnings(tmp_path):
    source = tmp_path / "old.mdl"
    source.write_text("x = 2 ~~|y = NOT KNOWN(x) ~~|", encoding="utf-8")
    result = runner.invoke(app, ["convert", str(source)])
    assert result.exit_code == 0
    assert "NOT KNOWN" in result.output
    assert "x: 2" in (tmp_path / "old.yaml").read_text("utf-8")


def test_wrong_arguments_are_explained(tmp_path, examples):
    epidemic, savings = str(examples / "epidemic.yaml"), str(examples / "savings.toml")
    cases = [
        (["run", epidemic, "--set", "population"], "name=number"),
        (["sensitivity", epidemic, "nope"], "available"),
        (["optimize", str(examples / "falling-rock.json"), "nope"], "optimization"),
        (["convert", savings, "-o", str(tmp_path / "x.txt")], "must end in"),
        (["convert", savings, "-o", savings], "overwrite"),
    ]
    for arguments, message in cases:
        result = runner.invoke(app, arguments)
        assert result.exit_code == 1, arguments
        assert message in result.output
    assert runner.invoke(app, ["--version"]).output.strip()


FISH = """
name: fishery
time: {start: 0, stop: 20, step: 0.25, method: rk4}
constants: {growth: 0.5, capacity: 1000, effort: 0.1}
stocks: {fish: {initial: 100, inflows: [births], outflows: [catch]}}
flows: {births: growth * fish * (1 - fish / capacity), catch: effort * fish}
data: {survey: {times: [1, 5, 9, 13, 17], values: [140, 430, 700, 780, 800]}}
scenarios: {quota: {set: {effort: 0.05}}}
forecasts: {f: {calibration: c, cutoffs: [10]}}
discovery:
  d:
    outcome: {variable: fish, min: 700}
    parameters: {growth: {min: 0.2, max: 0.8}, effort: {min: 0, max: 0.3}}
    runs: 200
information:
  i:
    options: [base, quota]
    objective: {variable: catch, goal: maximize}
    uncertain: {growth: {min: 0.05, max: 0.8}}
    runs: 200
sensitivity:
  shares: {method: sobol, runs: 32, parameters: {growth: {min: 0.2, max: 0.8}}}
calibration:
  c:
    observations: [{variable: fish, data: survey}]
    parameters: {growth: {min: 0, max: 2}}
    samples: 400
policies:
  p:
    objectives: [{variable: catch, goal: maximize}, {variable: fish, goal: maximize}]
    parameters: {effort: [0, 0.5]}
    population: 8
    generations: 3
tests: {alive: fish > 0}
"""


def _fish(folder, text=FISH):
    source = folder / "fish.yaml"
    source.write_text(text, encoding="utf-8")
    return str(source)


def test_calibrate_policy_and_sobol(tmp_path):
    source = _fish(tmp_path)
    for command, table, message in (
        ("calibrate", "samples", "growth"),
        ("policy", "front", "best compromises"),
        ("sensitivity", "bands", "Share of the variance of fish"),
    ):
        out = tmp_path / command
        result = runner.invoke(app, [command, source, "-o", str(out)])
        assert result.exit_code == 0, result.output
        assert message in result.output
        assert (out / f"{table}.parquet").exists()
        assert "<math" in (out / "report.html").read_text("utf-8")


def test_test_command_fails_with_the_model(tmp_path):
    source = _fish(tmp_path)
    good = runner.invoke(app, ["test", source, "-o", str(tmp_path / "t")])
    assert good.exit_code == 0, good.output
    assert "0 failed" in good.output
    assert (tmp_path / "t" / "tests.png").exists()
    bad = runner.invoke(app, ["test", _fish(tmp_path, FISH.replace("fish > 0", "fish < 200"))])
    assert bad.exit_code == 1
    assert "FAILED Alive: not true at time" in bad.output


def test_equations_equilibria_and_loops(tmp_path):
    source = _fish(tmp_path)
    assert "catch = effort * fish" in runner.invoke(app, ["equations", source]).output
    assert "\\frac" in runner.invoke(app, ["equations", source, "--latex"]).output
    result = runner.invoke(app, ["equilibria", source])
    # growth * (1 - x / capacity) = effort at x = 800, and nothing happens without fish.
    assert result.exit_code == 0, result.output
    assert "fish = 800" in result.output
    assert "unstable" in result.output
    result = runner.invoke(app, ["loops", source])
    assert result.exit_code == 0, result.output
    assert "fish -> " in result.output


def test_export_import_and_flatten(tmp_path):
    source = _fish(tmp_path)
    result = runner.invoke(app, ["export", source, "python"])
    assert result.exit_code == 0, result.output
    compile((tmp_path / "fish.py").read_text("utf-8"), "fish.py", "exec")
    result = runner.invoke(app, ["export", source, "cobol"])
    assert result.exit_code == 1
    assert "latex" in result.output

    text = tmp_path / "My model.tex"
    text.write_text(r"\frac{dx}{dt} = -k x, \quad x(0) = 5, \quad k = 0.1", encoding="utf-8")
    result = runner.invoke(app, ["import-latex", str(text)])
    assert result.exit_code == 0, result.output
    assert runner.invoke(app, ["validate", str(tmp_path / "My model.yaml")]).exit_code == 0

    parts = tmp_path / "parts.yaml"
    parts.write_text(
        "name: parts\n"
        "templates: {tank: {constants: {rate: 2}, stocks: {water: {net_flow: rate}}}}\n"
        "modules: {upper: {use: tank}}\n"
    )
    result = runner.invoke(app, ["flatten", str(parts)])
    assert result.exit_code == 0, result.output
    assert "upper_water" in (tmp_path / "parts-flat.yaml").read_text("utf-8")


def test_forecast_discover_and_information(tmp_path):
    source = _fish(tmp_path)
    for command, table, message in (
        ("forecast", "bands", "fish"),
        ("discover", "samples", "Importance"),
        ("information", "samples", "Knowing everything is worth"),
    ):
        out = tmp_path / command
        result = runner.invoke(app, [command, source, "-o", str(out)])
        assert result.exit_code == 0, result.output
        assert message in result.output
        assert (out / f"{table}.parquet").exists()
        assert (out / "report.html").exists()
        assert json.loads((out / "result.json").read_text("utf-8"))["kind"] == command
        missing = runner.invoke(app, [command, source, "nope"])
        assert missing.exit_code == 1
        assert "available" in missing.output


def test_tipping_finds_where_the_fish_die_out(tmp_path):
    source = _fish(tmp_path)
    result = runner.invoke(app, ["tipping", source, "effort", "0.1", "1", "--no-cycles"])
    assert result.exit_code == 0, result.output
    assert "at effort = 0.5" in result.output  # where the catch equals the growth
    wrong = runner.invoke(app, ["tipping", source, "nope", "0", "1"])
    assert wrong.exit_code == 1
    assert "Traceback" not in wrong.output


def test_tipping_prints_what_was_found(tmp_path, monkeypatch):
    found = {
        "branches": [{}, {}],
        "points": [
            {"kind": "fold", "parameter": 0.25, "values": {"fish": 3.5}, "message": "Collapse"}
        ],
        "message": "A note",
        "complete": False,
    }
    fake = create_autospec(continuation.tipping_points, return_value=found)
    monkeypatch.setattr(continuation, "tipping_points", fake)
    result = runner.invoke(
        app, ["tipping", _fish(tmp_path), "effort", "0", "1", "--set", "growth=0.4"]
    )
    assert result.exit_code == 0, result.output
    for text in ("2 branches", "fold at effort = 0.25", "fish = 3.5", "Collapse", "A note",
                 "time limit"):  # fmt: skip
        assert text in result.output
    assert fake.call_args.args[1:] == ("effort", 0, 1, {"growth": 0.4})


def test_import_data_writes_a_new_model(tmp_path):
    source = _fish(tmp_path)
    before = (tmp_path / "fish.yaml").read_text("utf-8")
    table = tmp_path / "counts.csv"
    table.write_text("year,boats,area\n1,10,north\n2,12,north\n3,,north\n1,5,south\n2,6,south\n")
    command = ["import-data", source, str(table), "--time", "year"]
    result = runner.invoke(
        app, [*command, "--split", "area", "--series", "boats:north=up", "--series",
              "boats:south=down"],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "down: 2 points" in result.output
    assert (tmp_path / "fish.yaml").read_text("utf-8") == before
    text = (tmp_path / "fish-data.yaml").read_text("utf-8")
    from stockflow.loader import loads

    data = loads(text, "yaml").data
    assert data["down"].values == [5, 6]
    assert data["up"].times[:2] == [1, 2]
    assert "survey" in data

    toml = tmp_path / "fish.toml"
    only = ["--split", "area", "--series", "boats:south=down", "-o", str(toml)]
    result = runner.invoke(app, [*command, *only])
    assert result.exit_code == 0, result.output
    assert loads(toml.read_text("utf-8"), "toml").data["down"].values == [5, 6]

    for arguments, message in (
        (["--series", "boats"], "COLUMN=NAME"),
        (["--series", "boats=x", "--split", "area"], "COLUMN:TEXT=NAME"),
        (["--series", "ships=x"], "ships"),
        (["--series", "boats=x", "-o", str(tmp_path / "x.txt")], "must end in"),
    ):
        wrong = runner.invoke(app, [*command, *arguments])
        assert wrong.exit_code == 1, arguments
        assert message in wrong.output
        assert "Traceback" not in wrong.output


def test_export_javascript_and_html(tmp_path, monkeypatch):
    source = _fish(tmp_path)
    result = runner.invoke(app, ["export", source, "javascript"])
    assert result.exit_code == 0, result.output
    script = next(p for p in tmp_path.iterdir() if p.suffix in (".js", ".mjs"))
    assert "fish" in script.read_text("utf-8")
    page = create_autospec(standalone.model_page, return_value="<!doctype html>")
    monkeypatch.setattr(standalone, "model_page", page)
    result = runner.invoke(app, ["export", source, "html"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "fish.html").read_text("utf-8") == "<!doctype html>"
    page.assert_called_once()
