"""Stories: text and charts of runs, for reading and as one file."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Response

from stockflow import standalone
from stockflow.compiler import CompiledModel, compile_model
from stockflow.results import RunOutput
from stockflow.simulate import override_time
from stockflow_jobs import Store
from stockflow_jobs.store import Missing

from ..dependencies import StoreDep, StoryDep, Theme, found, get_output
from ..models import compiled
from ..responses import page
from ..schemas import Story, StoryBody, StorySummary
from ..stories import check_story, shown_runs

router = APIRouter()


@router.get("/stories", tags=["stories"], response_model=list[StorySummary])
def list_stories(store: StoreDep) -> Any:
    return [{**row, "blocks": len(row["blocks"])} for row in store.stories()]


@router.post("/stories", tags=["stories"], status_code=201, response_model=Story)
def create_story(body: StoryBody, store: StoreDep) -> Any:
    return _save_story(uuid.uuid4().hex, body, store)


@router.get("/stories/{story_id}", tags=["stories"], response_model=Story)
def read_story(story: StoryDep, store: StoreDep) -> Any:
    return _with_runs(story, store)


@router.put("/stories/{story_id}", tags=["stories"], response_model=Story)
def update_story(story: StoryDep, body: StoryBody, store: StoreDep) -> Any:
    return _save_story(story["id"], body, store, existing=True)


@router.delete("/stories/{story_id}", tags=["stories"], status_code=204)
def delete_story(story: StoryDep, store: StoreDep) -> None:
    store.delete_story(story["id"])


@router.get("/stories/{story_id}/export.html", tags=["stories"])
def export_story(story: StoryDep, store: StoreDep, theme: Theme | None = None) -> Response:
    """The story as one file that works without this service."""
    parts = []
    for block in story["blocks"]:
        shown = _finished(block["run_id"], store) if "run_id" in block else None
        parts.append(standalone.StoryPart(block, *(shown or (None, None))))
    text = standalone.story_page(story["title"], story["description"], parts, theme)
    return page(text, f"story-{story['id'][:8]}")


def _finished(run_id: str, store: Store) -> tuple[CompiledModel, RunOutput] | None:
    run = store.run(run_id)
    if run is None or run["status"] != "succeeded":
        return None
    model = compiled(run["source"], run["format"])
    if changed := run["request"].get("time"):  # sliders must start from the curves of the run
        time = override_time(model.source.time, changed)
        model = compile_model(model.source.model_copy(update={"time": time}))
    return model, get_output(run, store)


def _save_story(
    story_id: str, body: StoryBody, store: Store, *, existing: bool = False
) -> dict[str, Any]:
    row = {"id": story_id, **body.model_dump(mode="json")}

    def check() -> None:
        check_story(body, lambda run_id: _finished(run_id, store))

    check()
    try:
        saved = store.save_story(row, shown_runs(row["blocks"]), existing=existing)
    except Missing:
        check()  # names the block whose run was deleted since the first check
        raise
    return _with_runs(found(store.story(story_id) if saved else None, "story"), store)


def _with_runs(story: dict[str, Any], store: Store) -> dict[str, Any]:
    rows = {run_id: store.run(run_id) for run_id in shown_runs(story["blocks"])}
    return {**story, "runs": {run_id: run for run_id, run in rows.items() if run}}
