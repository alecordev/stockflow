"""The FastAPI application: services, middleware, errors and lifecycle."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict

import redis
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from stockflow import __version__, documents
from stockflow.errors import ModelError
from stockflow.loader import issue_path
from stockflow.simulate import warm_up
from stockflow_jobs import Store
from stockflow_jobs.queue import make_celery

from .cache import Cache, NoCache, RedisCache
from .jobs import CeleryRunner, LocalRunner, Runner
from .limits import CLOSING, BodyLimit
from .models import load_examples
from .origin import OriginGuard
from .routes import router
from .settings import Settings, get_settings

log = logging.getLogger("stockflow_api")

_MAINTENANCE_SECONDS = 15
_CLOSE_SECONDS = 5
_LARGEST_DOCUMENT = 10_000_000  # bytes of a request besides an uploaded file


async def _model_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, ModelError)
    return JSONResponse({"detail": [asdict(issue) for issue in error.issues]}, 422)


async def _request_error(_: Request, error: Exception) -> JSONResponse:
    """The same shape as model errors, so that clients need one error format."""
    assert isinstance(error, RequestValidationError)
    issues = [
        {
            "path": issue_path(part for part in item["loc"] if part != "body"),
            "message": item["msg"].removeprefix("Value error, "),
        }
        for item in error.errors()
    ]
    return JSONResponse({"detail": issues}, 422)


class _Compress:
    """Gzip for everything except event streams, which must not be buffered."""

    def __init__(self, app: ASGIApp) -> None:
        self.plain = app
        self.gzip = GZipMiddleware(app, minimum_size=2000, compresslevel=5)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        events = scope["type"] == "http" and scope["path"].endswith("/events")
        await (self.plain if events else self.gzip)(scope, receive, send)


def _services(store: Store, settings: Settings) -> tuple[redis.Redis | None, Runner, Cache]:
    """Redis client, runner and cache: all of them on Redis, or none."""
    if not settings.redis_url:
        return None, LocalRunner(store, settings), NoCache()
    client = redis.Redis.from_url(
        settings.redis_url, socket_connect_timeout=1, socket_timeout=2, health_check_interval=30
    )
    celery = make_celery(settings.redis_url, settings.run_timeout_seconds, answer_seconds=5)
    return client, CeleryRunner(store, celery, client), RedisCache(client, settings.cache_seconds)


async def _maintain(jobs: Runner) -> None:
    while True:
        await asyncio.sleep(_MAINTENANCE_SECONDS)
        try:
            await run_in_threadpool(jobs.maintain)
        except Exception:  # keep trying: a run without a worker must not stay active forever
            log.exception("maintenance failed")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        CLOSING.clear()
        documents.start()
        store = Store(settings.data_dir.resolve())
        store.prepare()
        count = load_examples(store, settings.examples_dir)
        client, jobs, cache = _services(store, settings)
        await run_in_threadpool(jobs.start)
        warming = asyncio.create_task(run_in_threadpool(warm_up))  # for live simulations
        app.state.settings, app.state.store = settings, store
        app.state.jobs, app.state.cache, app.state.redis = jobs, cache, client
        log.info("ready: %d examples, %s queue, data in %s", count, jobs.name, store.folder)
        maintenance = asyncio.create_task(_maintain(jobs))
        try:
            yield
        finally:
            maintenance.cancel()
            CLOSING.set()
            documents.stop()
            await asyncio.gather(warming, return_exceptions=True)
            await run_in_threadpool(jobs.close)
            if client is not None:
                client.close()

    app = FastAPI(title="Stockflow API", version=__version__, lifespan=lifespan)
    app.add_middleware(_Compress)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.add_middleware(BodyLimit, limit=settings.max_upload_bytes + _LARGEST_DOCUMENT)
    app.add_middleware(  # last, so that it sees every request first
        OriginGuard, hosts=settings.allowed_hosts, origins=settings.cors_origins
    )
    app.add_exception_handler(ModelError, _model_error)
    app.add_exception_handler(RequestValidationError, _request_error)
    app.include_router(router)
    return app


def serve() -> None:
    """Entry point of the ``stockflow-api`` command."""
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        # Pages that follow a run keep a connection open and would hold up the shutdown.
        timeout_graceful_shutdown=_CLOSE_SECONDS,
    )
