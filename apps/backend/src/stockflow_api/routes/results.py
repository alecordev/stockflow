"""Results of runs: values, charts, reports, files and explanations."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from stockflow import __version__, documents, dominance
from stockflow.charts import build_figures, draw_plotly, render
from stockflow.report import chart_html, html_report
from stockflow.results import RunOutput, payload
from stockflow.simulate import override_time
from stockflow_jobs.execution import decided

from ..dependencies import CacheDep, OutputDep, RunDep, StoreDep, Theme, get_output
from ..limits import DRAWING, SLOW
from ..models import compiled, equations
from ..responses import SANDBOX, attachment

log = logging.getLogger("stockflow_api")
router = APIRouter()
_JSON_VALUES = 5_000_000  # each becomes a Python object


def _again(run: dict[str, Any], output: RunOutput, dataset: str) -> tuple[Any, ...]:
    """What is needed to repeat one simulation of a run: saved results lack hidden variables."""
    if output.kind != "simulate":
        raise HTTPException(409, "only simulations can be explained")
    found = next((d for d in output.meta["datasets"] if d["name"] == dataset), None)
    if found is None:
        raise HTTPException(404, "dataset not found")
    model = compiled(run["source"], run["format"])
    spec = override_time(model.model.time, run["request"].get("time"))
    model, _ = decided(model, run["request"].get("decisions"), run["request"].get("overrides"))
    constants = {k: v for k, v in found["parameters"].items() if k in model.constants}
    return model, constants, spec, run["request"].get("seed")


@router.get("/runs/{run_id}/loops", tags=["results"])
def run_loops(run: RunDep, output: OutputDep, dataset: str = "base") -> JSONResponse:
    model, constants, spec, seed = _again(run, output, dataset)
    return JSONResponse(dominance.loop_scores(model, constants, time=spec, seed=seed))


@router.get("/runs/{run_id}/causes", tags=["results"])
def run_causes(
    run: RunDep,
    output: OutputDep,
    variable: str,
    start: Annotated[float, Query(alias="from")],
    stop: Annotated[float, Query(alias="to")],
    dataset: str = "base",
) -> JSONResponse:
    model, constants, spec, seed = _again(run, output, dataset)
    found = dominance.causes(model, variable, start, stop, constants, time=spec, seed=seed)
    return JSONResponse(found)


@router.get("/runs/{run_id}/results", tags=["results"])
def run_results(
    output: OutputDep,
    variables: str | None = None,
    max_points: Annotated[int, Query(ge=10, le=20_000)] = 800,
) -> JSONResponse:
    # Array elements contain commas ("x[a,b]"), so split only outside brackets.
    names = None if variables is None else _split_names(variables)
    return JSONResponse(payload(output, names, max_points))


def _split_names(text: str) -> list[str]:
    names, depth, current = [], 0, ""
    for character in text + ",":
        depth += {"[": 1, "]": -1}.get(character, 0)
        if character == "," and depth == 0:
            names.append(current.strip())
            current = ""
        else:
            current += character
    return [name for name in names if name]


@router.get("/runs/{run_id}/charts/{chart_id}.{format}", tags=["results"])
def run_chart(
    run: RunDep,
    store: StoreDep,
    cache: CacheDep,
    chart_id: str,
    format: Literal["png", "svg", "html"],
    theme: Theme = "light",
    engine: Literal["matplotlib", "seaborn"] = "matplotlib",
) -> Response:
    # Results never change, so neither do their charts; a new version may draw them differently.
    key = f"{__version__}:{run['id']}:{chart_id}:{format}:{theme}:{engine}"
    kind = "image/png" if format == "png" else "image/svg+xml"
    if format != "html" and (image := cache.get(key)) is not None:
        return Response(image, media_type=kind, headers=SANDBOX)
    output = get_output(run, store)
    figure = next((f for f in build_figures(output) if f.id == chart_id), None)
    if figure is None:
        raise HTTPException(404, "chart not found")
    if format == "html":
        animate = output.kind in ("simulate", "optimize")
        text = chart_html(draw_plotly(figure, theme, animate=animate), theme)
        return Response(text, media_type="text/html", headers=SANDBOX)
    with DRAWING:
        image = render(figure, format, theme, engine)
    cache.set(key, image)
    return Response(image, media_type=kind, headers=SANDBOX)


@router.get("/runs/{run_id}/report.html", tags=["results"])
def run_report(run: RunDep, output: OutputDep, theme: Theme = "light") -> Response:
    text = html_report(output, theme, equations=equations(run["source"], run["format"]))
    return Response(text, media_type="text/html", headers=SANDBOX)


@router.get("/runs/{run_id}/report.{format}", tags=["results"])
def run_document(
    run: RunDep, output: OutputDep, cache: CacheDep, format: documents.DocumentFormat
) -> Response:
    """The report as a file to print or edit. Takes several seconds."""
    name = f"{output.meta['model']['name']}-{run['id'][:8]}.{format}"
    headers = attachment(name)
    kind = documents.MEDIA_TYPES[format]
    key = f"{__version__}:{run['id']}:report:{format}"
    if (content := cache.get(key)) is not None:
        return Response(content, media_type=kind, headers=headers)
    formulas = equations(run["source"], run["format"])
    try:
        with SLOW:
            with DRAWING:
                charts = documents.pictures(output, format)
            content = documents.write_document(output, format, charts, formulas)
    except documents.MissingProgram as error:
        raise HTTPException(501, str(error)) from None
    except documents.DocumentError as error:
        log.error("no %s report for run %s: %s", format, run["id"], error)
        raise HTTPException(500, str(error)) from None
    cache.set(key, content)
    return Response(content, media_type=kind, headers=headers)


@router.get("/runs/{run_id}/export.{format}", tags=["results"])
def run_export(
    run: RunDep, output: OutputDep, store: StoreDep, format: Literal["csv", "parquet", "json"]
) -> Response:
    name = f"{output.meta['model']['name']}-{run['id'][:8]}.{format}"
    headers = attachment(name)
    table = output.main_table
    if format == "json":
        if table.size > _JSON_VALUES:
            raise HTTPException(413, "too many values for JSON: use CSV or Parquet")
        return JSONResponse(payload(output), headers=headers)
    if format == "parquet":
        path = store.run_folder(run["id"]) / f"{_main_name(output)}.parquet"
        return FileResponse(path, headers=headers, media_type="application/vnd.apache.parquet")

    def rows() -> Iterator[str]:
        for start in range(0, len(table), 5000):
            yield table.iloc[start : start + 5000].to_csv(index=False, header=start == 0)

    return StreamingResponse(rows(), media_type="text/csv", headers=headers)


def _main_name(output: RunOutput) -> str:
    return next(name for name, table in output.tables.items() if table is output.main_table)
