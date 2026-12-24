"""Command line interface: ``stockflow --help``."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

import typer

from . import __version__, documents
from .analysis import run_optimization, run_sensitivity
from .charts import Engine, Theme, build_figures, render
from .compiler import CompiledModel, compile_model
from .decisions import run_calibration, run_policy, run_tests
from .discovery import run_discovery
from .documents import DocumentFormat
from .errors import ModelError, StockflowError
from .forecast import Score, run_forecast
from .graph import build_graph
from .information import run_information
from .loader import SUFFIXES, dumps, issue_path, load, loads
from .modules import flatten as expand_modules
from .report import html_report
from .results import (
    RunOutput,
    from_calibration,
    from_discovery,
    from_forecast,
    from_information,
    from_optimization,
    from_policy,
    from_sensitivity,
    from_simulations,
    from_tests,
)
from .schema import Model
from .simulate import override_time, run_scenarios
from .units import check_units
from .vensim import convert_file

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)

ModelFile = Annotated[Path, typer.Argument(help="Model file (.yaml, .toml, .json)", exists=True)]
Output = Annotated[Path | None, typer.Option("--out", "-o", help="Output folder")]
Overrides = Annotated[list[str] | None, typer.Option("--set", "-s", help="Constant, as name=value")]
ThemeOption = Annotated[Theme, typer.Option(help="Chart theme")]
EngineOption = Annotated[Engine, typer.Option(help="Library for the PNG charts")]


def _fail(message: str) -> typer.Exit:
    typer.secho(message, fg="red", err=True)
    return typer.Exit(1)


def _guard[T](action: Callable[[], T]) -> T:
    try:
        return action()
    except StockflowError as error:
        raise _fail(str(error)) from None


def _compile(path: Path) -> CompiledModel:
    return _guard(lambda: compile_model(load(path)))


def _pairs(items: list[str] | None) -> dict[str, float]:
    values = {}
    for item in items or []:
        name, _, text = item.partition("=")
        try:
            values[name.strip()] = float(text)
        except ValueError:
            raise _fail(f"--set needs name=number, got '{item}'") from None
    return values


def _progress(label: str) -> Callable[[float], None]:
    """A line that counts to 100%, only for people: it stays out of files and pipes."""
    if not sys.stderr.isatty():
        return lambda fraction: None
    last = -1

    def show(fraction: float) -> None:
        nonlocal last
        percent = int(100 * min(fraction, 1))
        if percent != last:
            last = percent
            end = "\n" if percent == 100 else ""
            typer.echo(f"\r{label}: {percent}%{end}", nl=False, err=True)

    return show


def _typeset(compiled: CompiledModel) -> list[dict[str, str]]:
    """The equations for a report. A report without them is better than none."""
    from . import symbolic  # imports SymPy, which takes long

    try:
        return symbolic.equations(compiled)
    except ModelError:
        return []


def _write(
    compiled: CompiledModel, output: RunOutput, folder: Path, theme: Theme, engine: Engine
) -> None:
    output.save(folder)
    output.main_table.to_csv(folder / "data.csv", index=False)
    for figure in build_figures(output):
        (folder / f"{figure.id}.png").write_bytes(render(figure, "png", theme, engine))
    page = html_report(output, theme, equations=_typeset(compiled))
    (folder / "report.html").write_text(page, encoding="utf-8")
    typer.echo(f"Wrote data, charts and report.html to {folder}")


@app.command()
def document(
    results: Annotated[Path, typer.Argument(help="Folder written by another command", exists=True)],
    format: Annotated[DocumentFormat, typer.Option("--format", "-f")] = "pdf",
    model: Annotated[Path | None, typer.Option(help="Adds the equations of this model")] = None,
) -> None:
    """Write the report of saved results as PDF or Word file. Needs Pandoc, and LaTeX for PDF."""
    try:
        output = RunOutput.load(results)
    except FileNotFoundError:
        raise _fail(f"{results} holds no results") from None
    equations = _typeset(_compile(model)) if model is not None else None
    charts = documents.pictures(output, format)
    content = _guard(lambda: documents.write_document(output, format, charts, equations))
    target = results / f"report.{format}"
    target.write_bytes(content)
    typer.echo(f"Wrote {target}")


@app.command()
def run(
    model: ModelFile,
    out: Output = None,
    scenario: Annotated[
        list[str] | None, typer.Option("--scenario", "-c", help="Repeatable; default: all")
    ] = None,
    set_: Overrides = None,
    method: Annotated[str | None, typer.Option(help="euler, heun, rk4 or rk45")] = None,
    step: Annotated[float | None, typer.Option(help="Integration step")] = None,
    stop: Annotated[float | None, typer.Option(help="Final time")] = None,
    seed: Annotated[int | None, typer.Option(help="Noise seed")] = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Simulate scenarios and write data, charts and a report."""
    compiled = _compile(model)

    def work() -> RunOutput:
        time = override_time(compiled.model.time, {"method": method, "step": step, "stop": stop})
        return from_simulations(
            compiled, run_scenarios(compiled, scenario, _pairs(set_), time=time, seed=seed)
        )

    output = _guard(work)
    stocks = [n for n in compiled.outputs if compiled.nodes[n].kind == "stock"]
    for dataset in output.meta["datasets"]:
        typer.secho(dataset["title"], bold=True)
        for name in stocks or list(dataset["summary"])[:10]:
            row = dataset["summary"][name]
            typer.echo(
                f"  {name:<36} {row['initial']:>12.5g} -> {row['final']:<12.5g}"
                f" min {row['min']:.5g}, max {row['max']:.5g}"
            )
    _write(compiled, output, out or Path("runs") / compiled.model.name, theme, engine)


def _named(items: dict[str, Any], name: str | None, what: str) -> Any:
    if not items:
        raise _fail(f"the model defines no {what}")
    if name is None:
        return next(iter(items.values()))
    if name not in items:
        raise _fail(f"unknown {what} '{name}'; available: {', '.join(items)}")
    return items[name]


@app.command()
def sensitivity(
    model: ModelFile,
    name: Annotated[str | None, typer.Argument(help="Definition; default: the first")] = None,
    out: Output = None,
    set_: Overrides = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Run a sensitivity analysis defined in the model: Monte Carlo or Sobol."""
    compiled = _compile(model)
    spec = _named(compiled.model.sensitivity, name, "sensitivity")
    result = _guard(
        lambda: run_sensitivity(compiled, spec, _pairs(set_), progress=_progress("Simulating"))
    )
    typer.echo(f"{result.runs - result.failed_runs} of {result.runs} runs succeeded")
    typer.echo(result.influence.round(3).to_string())
    for output, shares in (result.sobol or {}).items():
        typer.secho(f"Share of the variance of {output}", bold=True)
        typer.echo(shares.round(3).to_string())
    folder = out or Path("runs") / f"{compiled.model.name}-sensitivity"
    _write(compiled, from_sensitivity(compiled, result), folder, theme, engine)


@app.command()
def optimize(
    model: ModelFile,
    name: Annotated[str | None, typer.Argument(help="Definition; default: the first")] = None,
    out: Output = None,
    set_: Overrides = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Run an optimisation or a fit to data defined in the model."""
    compiled = _compile(model)
    spec = _named(compiled.model.optimization, name, "optimization")
    result = _guard(
        lambda: run_optimization(compiled, spec, _pairs(set_), progress=_progress("Searching"))
    )
    typer.echo(f"{spec.goal} {spec.variable}: {result.value:.6g} (baseline {result.baseline:.6g})")
    for parameter, value in result.parameters.items():
        typer.echo(f"  {parameter} = {value:.6g}")
    folder = out or Path("runs") / f"{compiled.model.name}-optimize"
    _write(compiled, from_optimization(compiled, result), folder, theme, engine)


@app.command()
def calibrate(
    model: ModelFile,
    name: Annotated[str | None, typer.Argument(help="Definition; default: the first")] = None,
    out: Output = None,
    set_: Overrides = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Find the ranges of parameters that agree with data (Bayesian calibration)."""
    compiled = _compile(model)
    spec = _named(compiled.model.calibration, name, "calibration")
    result = _guard(
        lambda: run_calibration(compiled, spec, _pairs(set_), progress=_progress("Sampling"))
    )
    table = result.parameters[["p05", "p50", "p95", "best", "before", "rhat", "ess"]]
    typer.echo(table.map(lambda value: f"{value:.5g}").to_string())
    if not result.converged:
        message = "The chains did not converge (rhat < 1.05, ess > 200): take more samples"
        typer.secho(message, fg="yellow", err=True)
    folder = out or Path("runs") / f"{compiled.model.name}-calibrate"
    _write(compiled, from_calibration(compiled, result), folder, theme, engine)


@app.command()
def policy(
    model: ModelFile,
    name: Annotated[str | None, typer.Argument(help="Definition; default: the first")] = None,
    out: Output = None,
    set_: Overrides = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Find the best compromises between several goals."""
    compiled = _compile(model)
    spec = _named(compiled.model.policies, name, "policies")
    result = _guard(
        lambda: run_policy(compiled, spec, _pairs(set_), progress=_progress("Searching"))
    )
    output = from_policy(compiled, result)
    typer.echo(f"{len(result.parameters)} best compromises, {result.evaluations} simulations")
    if not result.feasible:
        typer.secho("No policy meets all constraints; these come closest", fg="yellow", err=True)
    middle = result.objectives[result.balanced]
    for goal, now, value in zip(output.meta["objectives"], result.baseline, middle, strict=True):
        typer.echo(f"  {goal['label']}: {now:.5g} now, {value:.5g} balanced")
    for parameter, value in result.parameters.iloc[result.balanced].items():
        typer.echo(f"  {parameter} = {value:.6g}")
    folder = out or Path("runs") / f"{compiled.model.name}-policy"
    _write(compiled, output, folder, theme, engine)


@app.command()
def forecast(
    model: ModelFile,
    name: Annotated[str | None, typer.Argument(help="Definition; default: the first")] = None,
    out: Output = None,
    set_: Overrides = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Check whether the model would have predicted its data."""
    compiled = _compile(model)
    spec = _named(compiled.model.forecasts, name, "forecasts")
    result = _guard(
        lambda: run_forecast(compiled, spec, _pairs(set_), progress=_progress("Forecasting"))
    )
    for number, checked in enumerate(result.checks, 1):
        typer.secho(f"Check {number}: data up to {checked.cutoff:g}", bold=True)
        if not checked.converged:
            message = "The chains did not converge (rhat < 1.05, ess > 200): take more samples"
            typer.secho(f"  {message}", fg="yellow", err=True)
        for item in checked.forecasts:
            typer.echo(f"  {item.variable}: {_score(item.score)}")
    typer.secho("All checks", bold=True)
    for variable, _, score in result.scores:
        typer.echo(f"  {variable}: {_score(score)}")
    for warning in result.warnings:
        typer.secho(f"warning: {warning}", fg="yellow", err=True)
    folder = out or Path("runs") / f"{compiled.model.name}-forecast"
    _write(compiled, from_forecast(compiled, result), folder, theme, engine)


def _score(score: Score | None) -> str:
    if score is None:
        return "no data after the cutoff"
    skill = "undefined" if score.skill is None else f"{score.skill:.2f}"
    return (
        f"{score.points} points, rmse {score.rmse:.4g}, skill {skill}, "
        f"{score.coverage_50:.0%} in the 50% band, {score.coverage_90:.0%} in the 90% band"
    )


@app.command()
def discover(
    model: ModelFile,
    name: Annotated[str | None, typer.Argument(help="Definition; default: the first")] = None,
    out: Output = None,
    set_: Overrides = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Find the conditions that lead to an outcome."""
    compiled = _compile(model)
    spec = _named(compiled.model.discovery, name, "discovery")
    result = _guard(
        lambda: run_discovery(compiled, spec, _pairs(set_), progress=_progress("Simulating"))
    )
    done = result.runs - result.failed_runs
    typer.echo(f"{int(result.of_interest.sum())} of {done} runs are of interest")
    if result.failed_runs:
        typer.secho(f"{result.failed_runs} runs failed", fg="yellow", err=True)
    for number, box in enumerate(result.boxes, 1):
        typer.secho(
            f"Box {number}: coverage {box.coverage:.0%}, density {box.density:.0%}", bold=True
        )
        for parameter, limit in box.limits.items():
            low = "" if limit.min is None else f"{limit.min:.5g} <= "
            high = "" if limit.max is None else f" <= {limit.max:.5g}"
            typer.echo(f"  {low}{parameter}{high}  (p = {limit.p_value:.1g})")
    if not result.boxes:
        typer.echo("No conditions were found that tell the runs of interest apart")
    typer.secho("Importance", bold=True)
    for parameter, share in sorted(result.importance.items(), key=lambda item: -item[1]):
        typer.echo(f"  {share:4.0%}  {parameter}")
    folder = out or Path("runs") / f"{compiled.model.name}-discover"
    _write(compiled, from_discovery(compiled, result), folder, theme, engine)


@app.command()
def information(
    model: ModelFile,
    name: Annotated[str | None, typer.Argument(help="Definition; default: the first")] = None,
    out: Output = None,
    set_: Overrides = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Find what it is worth to know a constant before choosing a scenario."""
    compiled = _compile(model)
    spec = _named(compiled.model.information, name, "information")
    result = _guard(
        lambda: run_information(compiled, spec, _pairs(set_), progress=_progress("Simulating"))
    )
    output = from_information(compiled, result)
    unit = output.meta["objective"]["unit"]
    for option in output.meta["options"]:
        typer.echo(
            f"  {option['title']}: mean {option['mean']:.5g}, "
            f"best in {option['best_share']:.0%} of the futures"
        )
    typer.echo(f"Best without more information: {result.chosen}")
    typer.echo(f"Knowing everything is worth {result.perfect:.5g} {unit}".rstrip())
    for constant, item in sorted(result.values.items(), key=lambda pair: -pair[1].value):
        typer.echo(f"  {constant}: {item.value:.5g} ({item.low:.5g} to {item.high:.5g})")
    folder = out or Path("runs") / f"{compiled.model.name}-information"
    _write(compiled, output, folder, theme, engine)


@app.command("test")
def check(
    model: ModelFile,
    out: Output = None,
    set_: Overrides = None,
    theme: ThemeOption = "light",
    engine: EngineOption = "matplotlib",
) -> None:
    """Run the tests of the model and automatic ones. Exit code 1 if any fails."""
    compiled = _compile(model)
    report = _guard(lambda: run_tests(compiled, _pairs(set_)))
    for item in report.tests:
        word, color = ("ok    ", "green") if item.passed else ("FAILED", "red")
        typer.secho(word, fg=color, nl=False)
        typer.echo(f" {item.title}" + (f": {item.message}" if item.message else ""))
    typer.echo(f"{report.passed} passed, {report.failed} failed")
    if out is not None:
        _write(compiled, from_tests(compiled, report), out, theme, engine)
    if report.failed:
        raise typer.Exit(1)


@app.command()
def equations(
    model: ModelFile,
    latex: Annotated[bool, typer.Option("--latex", help="Print LaTeX")] = False,
) -> None:
    """Print the equations of a model."""
    from . import symbolic

    for item in _guard(lambda: symbolic.equations(_compile(model))):
        typer.echo(item["latex"] if latex else f"{item['id']} = {item['text']}")


@app.command()
def equilibria(model: ModelFile, set_: Overrides = None) -> None:
    """Find the states in which nothing changes, and whether they are stable."""
    from . import symbolic

    found = _guard(lambda: symbolic.equilibria(_compile(model), _pairs(set_)))
    for number, point in enumerate(found["points"], 1):
        period = f", oscillates with period {point['period']:.5g}" if point["period"] else ""
        typer.secho(f"{number}. {point['stability']}{period}", bold=True)
        for stock, value in point["values"].items():
            typer.echo(f"  {stock} = {value:.6g}")
    if found["message"]:
        typer.echo(found["message"])


@app.command()
def tipping(
    model: ModelFile,
    parameter: Annotated[str, typer.Argument(help="Constant to vary")],
    low: Annotated[float, typer.Argument(help="Start of its range")],
    high: Annotated[float, typer.Argument(help="End of its range")],
    set_: Overrides = None,
    cycles: Annotated[bool, typer.Option(help="Also follow oscillations")] = True,
) -> None:
    """Find values of a constant at which the behaviour of the model changes."""
    from . import continuation

    found = _guard(
        lambda: continuation.tipping_points(
            _compile(model), parameter, low, high, _pairs(set_), cycles=cycles
        )
    )
    typer.echo(f"{len(found['branches'])} branches of equilibria")
    for point in found["points"]:
        typer.secho(f"{point['kind']} at {parameter} = {point['parameter']:.6g}", bold=True)
        for stock, value in point["values"].items():
            typer.echo(f"  {stock} = {value:.6g}")
        if point["message"]:
            typer.echo(f"  {point['message']}")
    if not found["points"]:
        typer.echo("No tipping points in this range")
    if found["message"]:
        typer.echo(found["message"])
    if not found["complete"]:
        typer.secho("The search stopped at its time limit", fg="yellow", err=True)


@app.command("import-data")
def import_data(
    model: ModelFile,
    file: Annotated[Path, typer.Argument(help="Table (.csv, .tsv, .txt, .xlsx)", exists=True)],
    time: Annotated[str, typer.Option("--time", help="Column with numbers or dates")],
    series: Annotated[
        list[str],
        typer.Option("--series", help="COLUMN=NAME, repeatable; with --split COLUMN:TEXT=NAME"),
    ],
    unit: Annotated[str | None, typer.Option(help="Unit of time, if the model has none")] = None,
    origin: Annotated[str | None, typer.Option(help="Date at time 0, if there is none")] = None,
    sheet: Annotated[str | None, typer.Option(help="Sheet of a workbook")] = None,
    split: Annotated[str | None, typer.Option(help="Column whose text picks the series")] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output file")] = None,
) -> None:
    """Copy columns of a table into the data of a model, as a new file unless --out is the model."""
    from pydantic import ValidationError

    from . import tables

    chosen = []
    for item in series:
        column, equals, name = item.rpartition("=")
        text = None
        if split is not None:
            column, colon, text = column.partition(":")
            equals = equals and colon
        if not equals or not column or not name:
            form = "COLUMN=NAME" if split is None else "COLUMN:TEXT=NAME with --split"
            raise _fail(f"--series needs {form}, got '{item}'")
        chosen.append({"column": column, "name": name, "split_value": text})
    target = out or model.with_name(f"{model.stem}-data{model.suffix}")
    format, wanted = SUFFIXES.get(model.suffix.lower()), SUFFIXES.get(target.suffix.lower())
    if format is None or wanted is None:
        raise _fail("the model must end in .yaml, .toml or .json")
    try:
        options = tables.ImportOptions.model_validate(
            {"time": time, "series": chosen, "unit": unit, "origin": origin, "sheet": sheet,
             "split": split}
        )  # fmt: skip
    except ValidationError as error:
        messages = [f"{issue_path(e['loc'])}: {e['msg']}" for e in error.errors()]
        raise _fail("\n".join(m.replace("Value error, ", "") for m in messages)) from None
    source = model.read_text(encoding="utf-8")
    found = _guard(
        lambda: tables.import_data(source, format, file.read_bytes(), file.name, options)
    )
    for warning in found["warnings"]:
        typer.secho(f"warning: {warning}", fg="yellow", err=True)
    for item in found["series"]:
        left = f", {item['skipped']} skipped" if item["skipped"] else ""
        typer.echo(
            f"{item['name']}: {item['points']} points{left}, time {item['first']:g} to "
            f"{item['last']:g}, values {item['minimum']:g} to {item['maximum']:g}"
        )
    text = found["source"]
    if wanted != format:
        given = format  # the check above does not reach into the lambda
        text = dumps(_guard(lambda: loads(found["source"], given)), wanted)
    target.write_text(text, encoding="utf-8")
    typer.echo(f"Wrote {target}")


@app.command()
def loops(
    model: ModelFile,
    set_: Overrides = None,
    count: Annotated[int, typer.Option(help="Loops to list")] = 10,
) -> None:
    """Show which feedback loops dominate the behaviour, and how much."""
    from . import dominance

    found = _guard(lambda: dominance.loop_scores(_compile(model), _pairs(set_)))
    for loop in sorted(found["loops"], key=lambda item: -item["share"])[:count]:
        path = " -> ".join([*loop["nodes"], loop["nodes"][0]])
        typer.echo(f"  {100 * loop['share']:5.1f}%  {loop['polarity']}  {path}")
    if not found["complete"]:
        typer.echo("Only the strongest of many loops were examined")


@app.command()
def export(
    model: ModelFile,
    target: Annotated[
        str, typer.Argument(help="latex, python, julia, matlab, r, javascript or html")
    ],
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output file")] = None,
) -> None:
    """Write a model as a program, a LaTeX document, or a page with sliders (html)."""
    from . import exporters

    # A page is made by another module, whether or not the exporters list it.
    suffixes = {**exporters.TARGETS, "html": "html"}
    if target not in suffixes:
        raise _fail(f"unknown target '{target}'; available: {', '.join(suffixes)}")
    if target == "html":
        from . import standalone

        text = _guard(lambda: standalone.model_page(_compile(model)))
    else:
        text = _guard(lambda: exporters.export_model(_compile(model), target))
    path = out or model.with_suffix(f".{suffixes[target].lstrip('.')}")
    path.write_text(text, encoding="utf-8")
    typer.echo(f"Wrote {path}")


@app.command("import-latex")
def import_latex(
    source: Annotated[Path, typer.Argument(help="File with LaTeX equations", exists=True)],
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output file")] = None,
) -> None:
    """Make a model from differential equations written in LaTeX."""
    from . import symbolic

    slug = re.sub(r"[^a-z0-9]+", "-", source.stem.lower()).strip("-") or "imported"
    found = _guard(lambda: symbolic.import_latex(source.read_text(encoding="utf-8"), slug))
    _save_model(found, source, out or source.with_suffix(".yaml"))


@app.command()
def flatten(
    model: ModelFile,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output file")] = None,
) -> None:
    """Write out all modules of a model as ordinary variables."""
    found = _guard(lambda: expand_modules(load(model)))
    _save_model(found, model, out or model.with_name(f"{model.stem}-flat{model.suffix}"))


@app.command()
def validate(model: ModelFile) -> None:
    """Check a model, including the consistency of its units."""
    compiled = _compile(model)
    for issue in check_units(compiled.model):
        typer.secho(f"units: {issue}", fg="yellow")
    typer.echo(f"{model}: valid, {len(compiled.outputs)} variables")


@app.command()
def graph(model: ModelFile, loops: Annotated[int, typer.Option(help="Loops to list")] = 20) -> None:
    """Show feedback loops (R reinforcing, B balancing)."""
    found = build_graph(_compile(model))
    typer.echo(f"{len(found.nodes)} variables, {len(found.edges)} links, {len(found.loops)} loops")
    for loop in found.loops[:loops]:
        typer.echo(f"  {loop.polarity}  {' -> '.join([*loop.nodes, loop.nodes[0]])}")


@app.command()
def convert(
    source: Annotated[Path, typer.Argument(help="Vensim .mdl or a model file", exists=True)],
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output file")] = None,
) -> None:
    """Convert Vensim models, or change between YAML, TOML and JSON."""

    def work() -> Model:
        if source.suffix.lower() == ".mdl":
            conversion = convert_file(source)
            for warning in conversion.warnings:
                typer.secho(f"warning: {warning}", fg="yellow", err=True)
            return conversion.model
        return load(source)

    _save_model(_guard(work), source, out or source.with_suffix(".yaml"))


def _save_model(model: Model, source: Path, target: Path) -> None:
    format = SUFFIXES.get(target.suffix.lower())
    if format is None:
        raise _fail("the output must end in .yaml, .toml or .json")
    if target.exists() and target.resolve() == source.resolve():
        raise _fail("the output would overwrite the source; use --out")
    target.write_text(dumps(model, format), encoding="utf-8")
    typer.echo(f"Wrote {target}")


@app.command()
def schema(
    kind: Annotated[Literal["model"], typer.Argument()] = "model",
) -> None:
    """Print the JSON Schema, for editor completion."""
    typer.echo(json.dumps(Model.model_json_schema(), indent=2))


def _version(show: bool) -> None:
    if show:
        typer.echo(__version__)
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[bool, typer.Option("--version", callback=_version, is_eager=True)] = False,
) -> None:
    """System-dynamics modelling with plain configuration files."""
