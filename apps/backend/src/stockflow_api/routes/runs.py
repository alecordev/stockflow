"""Runs: start, follow, cancel and delete."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

from stockflow_jobs import FINISHED
from stockflow_jobs.execution import resolve
from stockflow_jobs.store import InUse, Missing

from ..dependencies import JobsDep, RunDep, SettingsDep, StoreDep, found, get_model
from ..jobs import QueueUnavailable
from ..models import compiled, detail, graph
from ..schemas import KIND_NAMES, Run, RunDocument, RunRequest

log = logging.getLogger("stockflow_api")
router = APIRouter()

_EVENT_SECONDS = 0.2
_KEEPALIVE_SECONDS = 15


@router.post("/runs", tags=["runs"], status_code=202, response_model=Run)
def start_run(body: RunRequest, store: StoreDep, jobs: JobsDep, settings: SettingsDep) -> Any:
    row = get_model(body.model_id, store)
    model = compiled(row["source"], row["format"])
    request = body.model_dump(mode="json", exclude_unset=True) | {"kind": body.kind}
    resolve(model, request)
    if len(store.active_runs()) >= settings.max_queued_runs:
        raise HTTPException(429, "too many runs are waiting; try again later")
    run_id = uuid.uuid4().hex
    new = {
        "id": run_id,
        "model_id": row["id"],
        "model_title": row["title"],
        "source": row["source"],
        "format": row["format"],
        "kind": body.kind,
        "name": body.name.strip() or KIND_NAMES[body.kind],
        "request": request,
    }
    try:
        store.add_run(new)
    except Missing:
        raise HTTPException(404, "model not found") from None
    try:
        jobs.submit(run_id)
    except QueueUnavailable:
        log.exception("run %s could not be queued", run_id)
        store.delete_run(run_id)
        raise HTTPException(503, "the queue is not reachable; try again later") from None
    return found(store.run(run_id), "run")


@router.get("/runs", tags=["runs"], response_model=list[Run])
def list_runs(
    store: StoreDep,
    model_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> Any:
    return store.runs(model_id, limit)


@router.get("/runs/{run_id}", tags=["runs"], response_model=Run)
def read_run(run: RunDep) -> Any:
    return run


@router.post("/runs/{run_id}/cancel", tags=["runs"], response_model=Run)
def cancel_run(run: RunDep, store: StoreDep) -> Any:
    if run["status"] not in FINISHED:
        store.request_cancel(run["id"])
    return found(store.run(run["id"]), "run")


@router.delete("/runs/{run_id}", tags=["runs"], status_code=204)
def delete_run(run: RunDep, store: StoreDep) -> None:
    if run["status"] not in FINISHED:
        raise HTTPException(409, "cancel the run before deleting it")
    try:
        store.delete_run(run["id"])
    except InUse:
        raise HTTPException(409, "a story shows this run: change the story first") from None


@router.get("/runs/{run_id}/events", tags=["runs"], response_class=StreamingResponse)
def run_events(run: RunDep, store: StoreDep) -> StreamingResponse:
    """Server-sent events: the run after every change, until it finishes."""

    async def stream() -> AsyncIterator[str]:
        previous, quiet = "", 0.0
        while True:
            row = await run_in_threadpool(store.run, run["id"])
            if row is None:
                return
            text = Run.model_validate(row).model_dump_json()
            if text != previous:
                previous, quiet = text, 0.0
                yield f"event: run\ndata: {text}\n\n"
            elif quiet >= _KEEPALIVE_SECONDS:
                quiet = 0.0
                yield ": keep-alive\n\n"
            if row["status"] in FINISHED:
                return
            await asyncio.sleep(_EVENT_SECONDS)
            quiet += _EVENT_SECONDS

    headers = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


@router.get("/runs/{run_id}/source", tags=["runs"], response_model=RunDocument)
def run_source(run: RunDep) -> Any:
    """The model as it was executed: stories and results must not follow later edits."""
    return {**detail(run), "graph": graph(run["source"], run["format"])}
