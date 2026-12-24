"""What routes receive: services of the application and the rows that a path names."""

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path
from typing import Annotated, Any, Literal

import redis
from fastapi import Depends, HTTPException, Request

from stockflow.results import RunOutput
from stockflow_jobs import Store

from .cache import Cache
from .jobs import Runner
from .settings import Settings

Theme = Literal["light", "dark"]


def get_store(request: Request) -> Store:
    store: Store = request.app.state.store
    return store


def get_jobs(request: Request) -> Runner:
    jobs: Runner = request.app.state.jobs
    return jobs


def get_cache(request: Request) -> Cache:
    cache: Cache = request.app.state.cache
    return cache


def get_redis(request: Request) -> redis.Redis | None:
    client: redis.Redis | None = request.app.state.redis
    return client


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


StoreDep = Annotated[Store, Depends(get_store)]
JobsDep = Annotated[Runner, Depends(get_jobs)]
CacheDep = Annotated[Cache, Depends(get_cache)]
RedisDep = Annotated[redis.Redis | None, Depends(get_redis)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]


def found(row: dict[str, Any] | None, what: str) -> dict[str, Any]:
    """The row, or 404: others may delete it at any time, also while a request works."""
    if row is None:
        raise HTTPException(404, f"{what} not found")
    return row


def get_model(model_id: str, store: StoreDep) -> dict[str, Any]:
    return found(store.model(model_id), "model")


def get_run(run_id: str, store: StoreDep) -> dict[str, Any]:
    return found(store.run(run_id), "run")


ModelDep = Annotated[dict[str, Any], Depends(get_model)]


def get_story(story_id: str, store: StoreDep) -> dict[str, Any]:
    return found(store.story(story_id), "story")


StoryDep = Annotated[dict[str, Any], Depends(get_story)]
RunDep = Annotated[dict[str, Any], Depends(get_run)]


class Results:
    """Recently used results. They never change once saved, but some are very large."""

    def __init__(self, limit: int) -> None:
        self.limit = limit  # bytes
        self._kept: OrderedDict[Path, tuple[RunOutput, int]] = OrderedDict()
        self._lock = threading.Lock()

    def __call__(self, folder: Path) -> RunOutput:
        with self._lock:
            if folder in self._kept:
                self._kept.move_to_end(folder)
                return self._kept[folder][0]
        output = RunOutput.load(folder)
        size = sum(int(table.memory_usage().sum()) for table in output.tables.values())
        if size <= self.limit:
            with self._lock:
                self._kept[folder] = output, size
                while sum(used for _, used in self._kept.values()) > self.limit:
                    self._kept.popitem(last=False)
        return output


load_output = Results(limit=256_000_000)


def get_output(run: RunDep, store: StoreDep) -> RunOutput:
    if run["status"] != "succeeded":
        raise HTTPException(409, f"results are not available: the run is {run['status']}")
    try:
        return load_output(store.run_folder(run["id"]))
    except FileNotFoundError:
        raise HTTPException(410, "the result files of this run are gone") from None


OutputDep = Annotated[RunOutput, Depends(get_output)]
