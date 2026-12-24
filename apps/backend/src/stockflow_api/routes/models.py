"""Models: documents, versions, import and export, and what is computed from them at once."""

from __future__ import annotations

import json
import math
import time
import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Form, HTTPException, Path, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError

from stockflow import continuation, exporters, standalone, symbolic, tables
from stockflow.errors import Issue, ModelError, StockflowError
from stockflow.loader import dumps
from stockflow.patch import patch
from stockflow.results import from_simulations, payload
from stockflow.simulate import override_time, run_scenarios
from stockflow.units import check_units
from stockflow.vensim import convert_bytes
from stockflow_jobs import Store
from stockflow_jobs.execution import decided
from stockflow_jobs.store import InUse

from ..dependencies import ModelDep, SettingsDep, StoreDep, found
from ..limits import LIVE, SLOW
from ..models import compiled, detail, equations, graph, row_for, with_title
from ..responses import attachment, page
from ..schemas import (
    DataImportBody,
    Document,
    Equations,
    Format,
    Graph,
    ImportResult,
    LatexBody,
    LiveRequest,
    ModelDetail,
    ModelSummary,
    PatchRequest,
    SourceBody,
    ValidationIssue,
    ValidationResult,
    Version,
    VersionDetail,
)
from ..settings import Settings

router = APIRouter()
Number = Annotated[int, Path(ge=1, le=2**63 - 1)]  # what SQLite can hold
_LARGEST_FIELD = 10_000_000


class _LargeFields(APIRoute):
    """Form fields as large as a model may be; the default ends at 1 MB."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def read_first(request: Request) -> Response:
            await request.form(max_part_size=_LARGEST_FIELD)  # the request keeps what was read
            return await handle(request)

        return read_first


_with_documents = APIRouter(route_class=_LargeFields)

_LIVE_SECONDS = 3
_LIVE_VALUES = 2_000_000
_LIVE_AGENTS = 200_000


def _require_editable(row: dict[str, Any]) -> None:
    if row["builtin"]:
        raise HTTPException(403, "bundled examples are read-only: duplicate the model to change it")


@router.get("/models", tags=["models"], response_model=list[ModelSummary])
def list_models(store: StoreDep) -> Any:
    return store.models()


@router.post("/models", tags=["models"], status_code=201, response_model=ModelDetail)
def create_model(body: SourceBody, store: StoreDep) -> Any:
    return _create(store, body.source, body.format)


def _create(store: Store, source: str, format: Format) -> dict[str, Any]:
    model_id = uuid.uuid4().hex
    store.save_model(row_for(model_id, source, format))
    return detail(found(store.model(model_id), "model"))


def _replace(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    saved = store.save_model(row, existing=True)
    return detail(found(store.model(row["id"]) if saved else None, "model"))


@router.post("/models/validate", tags=["models"])
def validate_model(body: SourceBody) -> ValidationResult:
    try:
        model = compiled(body.source, body.format).model
    except ModelError as error:
        return ValidationResult(valid=False, errors=_issues(error.issues), warnings=[])
    return ValidationResult(valid=True, errors=[], warnings=_issues(check_units(model)))


def _issues(issues: list[Issue]) -> list[ValidationIssue]:
    return [ValidationIssue(path=i.path, message=i.message) for i in issues]


def _upload(file: UploadFile, settings: Settings) -> bytes:
    limit = settings.max_upload_bytes
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"the file is larger than {limit:,} bytes")
    return data


@router.post("/models/data/preview", tags=["models"])
def preview_data(
    file: UploadFile, settings: SettingsDep, sheet: Annotated[str | None, Form()] = None
) -> JSONResponse:
    """What a table of measurements contains, before anything is taken from it."""
    data = _upload(file, settings)
    return JSONResponse(tables.preview(data, file.filename or "data.csv", sheet or None))


@_with_documents.post("/models/data/import", tags=["models"])
def import_measurements(
    file: UploadFile, settings: SettingsDep, body: Annotated[str, Form()]
) -> JSONResponse:
    try:
        chosen = DataImportBody.model_validate_json(body)
    except ValidationError as error:
        raise RequestValidationError(error.errors()) from error
    data, name = _upload(file, settings), file.filename or "data.csv"
    return JSONResponse(
        tables.import_data(chosen.source, chosen.format, data, name, chosen.options)
    )


router.include_router(_with_documents)


@router.post("/models/import/vensim", tags=["models"])
def import_vensim(file: UploadFile, settings: SettingsDep) -> ImportResult:
    result = convert_bytes(_upload(file, settings), file.filename or "model.mdl")
    return ImportResult(source=dumps(result.model), warnings=result.warnings)


@router.post("/models/import/latex", tags=["models"])
def import_latex(body: LatexBody) -> ImportResult:
    model = symbolic.import_latex(body.text, body.name)
    return ImportResult(source=dumps(model), warnings=[])


@router.post("/models/patch", tags=["models"])
def patch_source(body: PatchRequest) -> Document:
    return Document(source=patch(body.source, body.format, body.definition), format=body.format)


@router.post("/models/live", tags=["models"])
def simulate_live(body: LiveRequest) -> JSONResponse:
    """Simulate at once, in this process, within narrow limits."""
    model = compiled(body.source, body.format)
    model, body.overrides = decided(model, body.decisions, body.overrides)
    chosen = override_time(model.model.time, body.time.model_dump() if body.time else None)
    names = body.scenarios or ([] if body.overrides else ["base"])
    points = chosen.steps // chosen.save_every + 1
    if points * len(model.outputs) * (len(names) + bool(body.overrides)) > _LIVE_VALUES:
        raise _too_large()
    # One step of a very large population could exhaust the memory of the API.
    if any(group.max_count > _LIVE_AGENTS for group in model.model.agents.values()):
        raise _too_large()
    began = math.inf

    def progress(_: float) -> None:
        if time.monotonic() - began > _LIVE_SECONDS:
            raise _too_large()

    with LIVE:
        began = time.monotonic()  # waiting for a turn does not count
        try:
            runs = run_scenarios(model, names, body.overrides, time=chosen, progress=progress)
        except ModelError:
            raise
        except StockflowError as error:
            raise ModelError([Issue("", str(error))]) from error
    return JSONResponse(payload(from_simulations(model, runs), body.variables, body.max_points))


def _too_large() -> HTTPException:
    return HTTPException(413, "the simulation takes too long to run live: start a normal run")


@router.get("/models/{model_id}", tags=["models"], response_model=ModelDetail)
def read_model(row: ModelDep) -> Any:
    return detail(row)


@router.put("/models/{model_id}", tags=["models"], response_model=ModelDetail)
def update_model(row: ModelDep, body: SourceBody, store: StoreDep) -> Any:
    _require_editable(row)
    return _replace(store, row_for(row["id"], body.source, body.format))


@router.delete("/models/{model_id}", tags=["models"], status_code=204)
def delete_model(row: ModelDep, store: StoreDep) -> None:
    _require_editable(row)
    try:
        store.delete_model(row["id"])  # workers notice that their run is gone and stop
    except InUse:
        raise HTTPException(409, "a story shows a run of this model: change it first") from None


@router.post(
    "/models/{model_id}/duplicate", tags=["models"], status_code=201, response_model=ModelDetail
)
def duplicate_model(row: ModelDep, store: StoreDep) -> Any:
    source = with_title(row["source"], row["format"], f"{row['title']} (copy)")
    return _create(store, source, row["format"])


@router.get("/models/{model_id}/graph", tags=["models"], response_model=Graph)
def model_graph(row: ModelDep) -> Any:
    return graph(row["source"], row["format"])


@router.get("/models/{model_id}/versions", tags=["models"], response_model=list[Version])
def list_versions(row: ModelDep, store: StoreDep) -> Any:
    return store.versions(row["id"])


def _version(model_id: str, number: int, store: Store) -> dict[str, Any]:
    return found(store.version(model_id, number), "version")


@router.get("/models/{model_id}/versions/{number}", tags=["models"], response_model=VersionDetail)
def read_version(row: ModelDep, number: Number, store: StoreDep) -> Any:
    return _version(row["id"], number, store)


@router.post(
    "/models/{model_id}/versions/{number}/restore", tags=["models"], response_model=ModelDetail
)
def restore_version(row: ModelDep, number: Number, store: StoreDep) -> Any:
    _require_editable(row)
    old = _version(row["id"], number, store)
    return _replace(store, row_for(row["id"], old["source"], old["format"]))


@router.get("/models/{model_id}/equations", tags=["models"], response_model=Equations)
def model_equations(row: ModelDep) -> Any:
    return {"equations": equations(row["source"], row["format"])}


@router.get("/models/{model_id}/equilibria", tags=["models"])
def model_equilibria(row: ModelDep, overrides: str = "{}") -> JSONResponse:
    model = compiled(row["source"], row["format"])
    values = _numbers(overrides)
    with SLOW:
        return JSONResponse(symbolic.equilibria(model, values))


def _numbers(overrides: str) -> dict[str, float]:
    try:
        return {str(k): float(v) for k, v in json.loads(overrides).items()}
    except (ValueError, TypeError, AttributeError) as error:
        message = "must be a JSON object of numbers"
        raise ModelError([Issue("overrides", message)]) from error


@router.get("/models/{model_id}/tipping", tags=["models"])
def model_tipping(
    row: ModelDep,
    parameter: str,
    low: Annotated[float, Query(alias="from")],
    high: Annotated[float, Query(alias="to")],
    overrides: str = "{}",
    cycles: bool = True,
) -> JSONResponse:
    """Steady states while one constant varies. Takes up to ten seconds."""
    model, values = compiled(row["source"], row["format"]), _numbers(overrides)
    with SLOW:
        points = continuation.tipping_points(model, parameter, low, high, values, cycles=cycles)
    return JSONResponse(points)


@router.get("/models/{model_id}/export/{target}", tags=["models"])
def export_model(
    row: ModelDep,
    target: Literal["latex", "python", "julia", "matlab", "r", "javascript", "html"],
) -> Response:
    model = compiled(row["source"], row["format"])
    if target == "html":
        return page(standalone.model_page(model), row["name"])
    text = exporters.export_model(model, target)
    # MATLAB accepts only identifiers as file names; they suit the other targets as well.
    name = f"{row['name'].replace('-', '_')}.{exporters.TARGETS[target].lstrip('.')}"
    return Response(text, media_type="text/plain; charset=utf-8", headers=attachment(name))
