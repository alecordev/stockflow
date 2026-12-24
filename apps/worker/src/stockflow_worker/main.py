"""The ``stockflow-worker`` command."""

from __future__ import annotations

import sys

from celery import Celery, signals

from stockflow_jobs import JobSettings, Store
from stockflow_jobs.execution import execute, join_pool, warm_up_in_background
from stockflow_jobs.queue import RUN_TASK, make_celery


def create_worker(settings: JobSettings) -> Celery:
    """A Celery application that knows how to execute runs."""
    if not settings.redis_url:
        raise SystemExit("set STOCKFLOW_REDIS_URL, for example redis://localhost:6379/0")
    app = make_celery(settings.redis_url, settings.run_timeout_seconds)
    folder, timeout = settings.data_dir.resolve(), settings.run_timeout_seconds

    def run(run_id: str) -> None:
        execute(run_id, str(folder), timeout)

    app.task(name=RUN_TASK)(run)
    return app


def arguments(settings: JobSettings, platform: str = sys.platform) -> list[str]:
    """Command line of the Celery worker."""
    # Celery has no process pool on Windows; "solo" runs one task at a time, for development.
    pool = "solo" if platform == "win32" else "prefork"
    return ["worker", "--loglevel=INFO", f"--pool={pool}", f"--concurrency={settings.workers}"]


def _process_started(**_: object) -> None:
    join_pool()
    # Celery stops a process that needs more than four seconds here.
    warm_up_in_background()


def main() -> None:
    settings = JobSettings()
    app = create_worker(settings)
    Store(settings.data_dir.resolve()).prepare()
    chosen = arguments(settings)
    if "--pool=solo" in chosen:
        warm_up_in_background()
    else:
        signals.worker_process_init.connect(_process_started)
    app.worker_main(chosen)
