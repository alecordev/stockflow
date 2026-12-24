"""Whether the service and what it needs are there."""

from __future__ import annotations

import sqlite3

import redis
from fastapi import APIRouter, Response

from stockflow import __version__, documents

from ..dependencies import JobsDep, RedisDep, StoreDep
from ..schemas import Health, Readiness

router = APIRouter()


@router.get("/health", tags=["service"])
async def health() -> Health:
    """The process answers, also when all threads work. See /ready for the services it needs."""
    return Health(version=__version__)


@router.get("/ready", tags=["service"])
def readiness(store: StoreDep, jobs: JobsDep, client: RedisDep, response: Response) -> Readiness:
    try:
        store.active_runs()
        database = True
    except sqlite3.Error:
        database = False
    reachable = None
    if client is not None:
        try:
            reachable = bool(client.ping())
        except redis.RedisError:
            reachable = False
    ready = database and reachable is not False
    response.status_code = 200 if ready else 503
    return Readiness(
        ready=ready,
        database=database,
        queue=jobs.name,
        redis=reachable,
        documents=documents.available(),
    )
